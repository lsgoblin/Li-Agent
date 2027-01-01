import asyncio
from dataclasses import replace

import pytest

from coding_agent.host.runtime import run_task
from coding_agent.host.config import Config
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.plugins.search import discovery


@pytest.fixture
def rg_available():
    try:
        discovery._rg_path()
    except FileNotFoundError as exc:
        pytest.skip(str(exc))


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    for file in ("src/a.txt", "src/nested/b.txt", "ignored/c.txt", ".git/internal.txt"):
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("header\nMarker 中文\n", encoding="utf-8")
    return root


def test_discovery_tools_are_opt_in(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_DISCOVERY_TOOLS", "true")
    assert Config.from_env().discovery_tools
    assert not {"grep", "find", "ls"}.intersection(build_default_registry().names())
    monkeypatch.setenv("AGENT_DISCOVERY_TOOLS", "invalid")
    with pytest.raises(ValueError, match="AGENT_DISCOVERY_TOOLS"):
        Config.from_env()


async def test_find_and_grep_respect_scope_ignore_and_limits(workspace, rg_available):
    tools = build_default_registry(str(workspace), discovery_tools=True)
    find, grep = tools.get("find"), tools.get("grep")

    found = await find.execute("**/*.txt")
    assert found.ok and found.content.splitlines() == ["src/a.txt", "src/nested/b.txt"]
    found = await find.execute("src/**/*.txt", limit=1)
    assert found.ok and found.content.splitlines()[0] == "src/a.txt"
    assert found.meta == {"count": 1, "truncated": True}
    assert (await find.execute("*.missing")).content == "未找到匹配文件。"

    matches = await grep.execute("marker 中文", literal=True, ignore_case=True)
    assert matches.ok and matches.content.splitlines() == [
        "src/a.txt:2:Marker 中文", "src/nested/b.txt:2:Marker 中文",
    ]
    assert (await grep.execute("Marker", path="src/a.txt")).content == "a.txt:2:Marker 中文"
    assert (await grep.execute("unmatched")).content == "未找到匹配行。"
    assert not (await grep.execute("[")).ok
    (workspace / "many.txt").write_text(("Marker " + "中" * 100 + "\n") * 100, encoding="utf-8")
    bounded = await grep.execute("Marker", path="many.txt", limit=1000)
    assert bounded.ok and bounded.meta["truncated"]
    assert bounded.meta["count"] < 100
    assert len("\n".join(bounded.content.splitlines()[:-1]).encode("utf-8")) <= discovery.MAX_BYTES


async def test_ls_and_validation(workspace):
    tools = build_default_registry(str(workspace), discovery_tools=True)
    result = await tools.get("ls").execute()
    assert result.ok and result.content.splitlines() == [".git/", ".gitignore", "ignored/", "src/"]
    for name, args in (("grep", {"pattern": "Marker"}), ("find", {"pattern": "*.txt"}), ("ls", {})):
        tool = tools.get(name)
        assert not (await tool.execute(path="..", **args)).ok
        assert not (await tool.execute(limit=True, **args)).ok


async def test_missing_rg_reports_setup_hint(workspace, monkeypatch):
    monkeypatch.setenv("PATH", str(workspace))
    tools = build_default_registry(str(workspace), discovery_tools=True)
    result = await tools.get("find").execute("*.txt")
    assert not result.ok and "ripgrep" in result.content
    assert (await tools.get("ls").execute()).ok


async def test_rg_startup_cancellation_reaps_process(workspace, rg_available, monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    launch = asyncio.create_subprocess_exec
    processes = []

    async def delayed_launch(*args, **kwargs):
        process = await launch(*args, **kwargs)
        processes.append(process)
        started.set()
        await release.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_launch)
    grep = build_default_registry(str(workspace), discovery_tools=True).get("grep")
    task = asyncio.create_task(grep.execute("Marker"))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
    finally:
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert processes[0].returncode is not None


async def test_live_agent_uses_discovery_tools(api_config, workspace, rg_available):
    config = replace(api_config, workspace=str(workspace), discovery_tools=True, max_steps=6)
    events = []
    async with asyncio.timeout(60):
        state = await run_task(
            "Use ls to list the workspace, find with pattern '*.txt', and grep for 'Marker'. "
            "Call each tool exactly once and use no other tools. Then summarize the matching files.",
            config, on_event=events.append,
        )
    assert state.finished
    completed = [e for e in events if e.kind == "tool_end"]
    assert len(completed) == 3
    results = {e.data["tool_name"]: e.data["result"] for e in completed}
    assert set(results) == {"grep", "find", "ls"}
    assert all(result.ok for result in results.values())
    assert results["find"].content.splitlines() == ["src/a.txt", "src/nested/b.txt"]
    assert "src/a.txt:2:Marker 中文" in results["grep"].content
    assert "src/" in results["ls"].content
