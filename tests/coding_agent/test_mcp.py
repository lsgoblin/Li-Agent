"""Harness integration with an actual local stdio process; no model or external service."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from coding_agent.builtin.mcp import ID, servers
from coding_agent.builtin.mcp import client
from coding_agent.harness.builder import AgentBuilder
from tests.coding_agent.harness.test_presets import host
from tests.coding_agent.test_plugin_commands import script


def server(**options):
    return {"enabled": True, "command": sys.executable,
            "args": ["-I", str(Path(__file__).with_name("mcp_fixture.py")), str(Path.cwd() / "events")],
            "allowed_tools": ["lookup"], **options}


def configured(host, **entries):
    return replace(host, plugin_config={ID: {"enabled": True, "servers": entries}})


def events():
    return Path("events").read_text().splitlines() if Path("events").exists() else []


def sdk():
    pytest.importorskip("mcp")
    pytest.importorskip("jsonschema")


async def test_sdk_stdio_discovery_and_call(host, capfd):
    sdk()
    agent = await AgentBuilder.build(configured(host, demo=server(max_calls=1)))
    name = "mcp__demo__lookup"
    async with agent.turn([]) as caps:
        assert name in caps.registry.names(), caps.diagnostics
        assert "mcp__demo__unknown" not in caps.registry.names()
        assert caps.tool_info[name].source == ID
        assert "INJECT_DESCRIPTION" not in caps.prompt[0]
        tool = caps.registry.get(name)
        assert not tool.parallel_safe and tool.parameters["required"] == ["number"]
        for kwargs in ({}, {"number": True}, {"number": 1, "extra": 2}):
            assert not (await tool.execute(**kwargs)).ok
        result = await tool.execute(number=42)
        assert result.ok and result.meta["untrusted"] and "INJECT_RESULT" in result.content, result
        assert json.loads(result.content.split("> ", 1)[1].splitlines()[0])["has_key"] is False
        assert "额度" in (await tool.execute(number=42)).content
    assert not (await tool.execute(number=42)).ok
    assert events()[1:] == ["lookup 42", "stop"]
    assert "private test stderr" not in capfd.readouterr().err


async def test_chat_inventory_and_explicit_probe(host, monkeypatch, capsys):
    sdk()
    config = configured(host, demo=server())
    text = await script(config, monkeypatch, capsys, "/mcp", "/tools", "/plugins doctor")
    assert "授权工具 lookup" in text and not events()
    text = await script(config, monkeypatch, capsys, "/mcp tools")
    assert "mcp__demo__lookup" in text
    assert len(events()) == 2 and events()[-1] == "stop"


async def test_disabled_project_only_and_inspection_never_connect(host, monkeypatch):
    settings = {"enabled": True, "servers": {"demo": server()}}
    Path(".coding-agent/settings.json").write_text(json.dumps({
        "mcpProjects": {str(host._bound_root): settings}, "plugin_config": {ID: settings}}))
    config = configured(host, demo=server())
    monkeypatch.setattr(client, "_sdk", lambda: pytest.fail("unexpected SDK import"))
    for item in (host, replace(host, preset_plugin_config={ID: settings}),
                 replace(config, read_only=True), replace(config, permissions="workspace-write"),
                 replace(config, plan_mode=True), replace(config, disabled_plugins=(ID,)),
                 replace(config, allowed_tools=("read",)), replace(config, preset="minimal"),
                 configured(host, demo=server(enabled=False))):
        agent = await AgentBuilder.build(item)
        async with agent.turn([]) as caps:
            assert not any(x.startswith("mcp__") for x in caps.registry.names())
    agent = await AgentBuilder.build(config)
    for messages, flags in [([], {"activate": False}), ([], {"delegated": True}),
                            ([{"role": "user", "content": "只在项目内写文件"}], {})]:
        async with agent.turn(messages, **flags) as caps:
            assert "mcp__demo__lookup" not in caps.registry.names()
    assert not events()


@pytest.mark.parametrize("options", [
    {"command": "python"}, {"args": "arbitrary"}, {"allowed_tools": []}, {"allowed_tools": ["*"]},
    {"allowed_tools": ["lookup", "lookup"]}, {"type": "streamable-http"}, {"timeout": True}, {"env": {}},
])
def test_reject_malformed_config(host, options):
    active, issues = servers(configured(host, bad=server(**options)))
    assert not active and issues


async def test_missing_sdk_does_not_block_other_tools(host, monkeypatch):
    def missing():
        raise ImportError("private sdk path")
    monkeypatch.setattr(client, "_sdk", missing)
    agent = await AgentBuilder.build(configured(host, demo=server()))
    async with agent.turn([]) as caps:
        assert "read" in caps.registry.names() and "mcp__demo__lookup" not in caps.registry.names()
        assert "uv sync --extra mcp" in str(caps.diagnostics) and "private sdk path" not in str(caps.diagnostics)


async def test_pagination_and_duplicate_names():
    class Pages:
        async def list_tools(self, *, cursor):
            return SimpleNamespace(tools=[SimpleNamespace(name=cursor or "first")],
                                   next_cursor=None if cursor else self.next_page)
    pages = Pages()
    pages.next_page = "second"
    assert list(await client._list(pages, ["second"])) == ["second"]
    pages.next_page = "first"
    with pytest.raises(ValueError):
        await client._list(pages, ["first"])


async def test_multiserver_revocation_and_budget(host):
    sdk()
    path = Path.home() / ".coding-agent/settings.json"
    values = {"demo": server(max_bytes=12), "other": server(allowed_tools=["lookup", "fail"]),
              "missing": server(command=str(Path.cwd() / "nonexistent"))}
    path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): {"enabled": True, "servers": values}}}))
    agent = await AgentBuilder.build(host)
    async with agent.turn([]) as caps:
        assert "missing" in str(caps.diagnostics)
        assert caps.prompt[0].count(client.GUIDANCE) == 1
        result = await caps.registry.get("mcp__demo__lookup").execute(number=5)
        assert result.ok and result.meta["truncated"] and result.meta["payload_bytes"] <= 12
        assert (await caps.registry.get("mcp__other__lookup").execute(number=7)).ok
        error = await caps.registry.get("mcp__other__fail").execute()
        assert not error.ok and "sk-fakeSecret" not in error.content
        values["other"]["args"].append("changed")
        path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): {"enabled": True, "servers": values}}}))
        assert not (await caps.registry.get("mcp__other__lookup").execute(number=8)).ok
        path.write_text("{}")
        assert not (await caps.registry.get("mcp__demo__lookup").execute(number=9)).ok
    assert [e for e in events() if e.startswith("lookup")] == ["lookup 5", "lookup 7"]
    assert events().count("stop") == 2


@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupt_and_timeout_never_replay(host, cancel):
    sdk()
    agent = await AgentBuilder.build(configured(host, demo=server(allowed_tools=["slow"], timeout=3)))
    async with agent.turn([]) as caps:
        run = caps.registry.get("mcp__demo__slow").execute
        task = asyncio.create_task(run())
        if cancel:
            async with asyncio.timeout(3):
                while "slow" not in events():
                    await asyncio.sleep(.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            result = await task
            assert not result.ok and result.meta["timed_out"], result
        assert not (await run()).ok
    assert events().count("slow") == 1 and events()[-1] == "stop"


async def test_main_loop_pairs_mcp_call_with_history(host, monkeypatch):
    """The model events exercise wiring only. The subprocess and session log are real."""
    from agent_ai.types import StreamEvent
    from coding_agent import app
    from coding_agent.core.session import SessionStore

    sdk()
    config = configured(host, demo=server())
    name, requests, emitted = "mcp__demo__lookup", [], []

    async def stream(messages, tools, **kwargs):
        requests.append(messages)
        assert name in [item["function"]["name"] for item in tools]
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_name=name, tool_call_id="lookup-1", tool_args_raw='{"number": 29}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app, "stream_chat", stream)
    state = await app.run_task("inspect ticket 29", config, on_event=emitted.append)
    assert state.finished and len(requests) == 2
    assert "INJECT_RESULT" not in requests[-1][0]["content"]
    assert [e.data["tool_name"] for e in emitted if e.kind == "tool_end"] == [name]
    saved = SessionStore(host.session_dir).load(state.session_id)
    result, = (m for m in saved.messages if m.get("tool_call_id") == "lookup-1")
    assert result["role"] == "tool" and "INJECT_RESULT" in result["content"]
    assert events()[1:] == ["lookup 29", "stop"]


async def test_discovery_timeout_reaps_process(host):
    sdk()
    options = server(args=["-I", "-c", "import os,time;print(os.getpid(),file=open('proc','w'));time.sleep(60)"],
                     timeout=1)
    agent = await AgentBuilder.build(configured(host, hung=options))
    async with asyncio.timeout(12), agent.turn([]) as caps:
        assert "hung" in str(caps.diagnostics) and "read" in caps.registry.names()
    if sys.platform != "win32":
        import os
        pid = int((Path.home() / "proc").read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_text_and_structured_content_share_budget():
    response = SimpleNamespace(content=[SimpleNamespace(type="text", text='{"ticket":42}')],
                               structured_content={"ticket": 42})
    assert json.loads(client._content(response, ())) == {"ticket": 42}
    response.content[0].text = "note"
    assert client._content(response, ()).splitlines() == ["note", '{"ticket": 42}']
    response.structured_content = {"result": "note"}
    assert client._content(response, ()) == "note"


async def test_cancel_during_start_skips_later_servers(host):
    sdk()
    options = server(args=["-I", "-c", "import os,time;print(os.getpid(),file=open('proc','w'));time.sleep(60)"])
    agent = await AgentBuilder.build(configured(host, first=options, second=server()))

    async def start():
        async with agent.turn([]):
            pytest.fail("unexpected completed discovery")

    path = Path.home() / "proc"
    async with asyncio.timeout(12):
        task = asyncio.create_task(start())
        while not path.exists() or not path.read_text():
            await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not events()
    if sys.platform != "win32":
        import os
        with pytest.raises(ProcessLookupError):
            os.kill(int(path.read_text()), 0)
