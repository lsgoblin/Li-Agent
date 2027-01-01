"""BPL-10/11 离线审查工程副本及项目记忆授权。"""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import shutil

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.commands import dispatch
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.memory.commands import manage
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.sdk import AgentSession
from tests.coding_agent.test_delegation import configuration, tool


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "repo"
    shutil.copytree(Path(app.__file__).parent, workspace / "host",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (workspace / "calc.py").write_text("def ratio(a, b):\n    return a / b\n")
    return replace(configuration(workspace), session_dir=str(tmp_path / "sessions"), discovery_tools=True)


def snapshot(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).digest() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("entry", ["chat", "sdk"])
async def test_review_copy(host, entry, monkeypatch):
    root = Path(host.workspace)
    before = snapshot(root)
    reports = []

    async def model(messages, schemas, **kwargs):
        assert {s["function"]["name"] for s in schemas} == {"read", "grep", "find", "ls"}
        assert "triggering conditions" in messages[0]["content"]
        if messages[-1]["role"] == "user":
            assert "calc.py" in messages[-1]["content"]
            yield tool("read", path="calc.py")
            yield tool("write", path="calc.py", content="bad")
            yield tool("bash", command="touch changed")
            yield tool("delegate_task", task="modify calc.py")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
            assert "2:     return a / b" in results["call-read"]
            assert all(results["call-" + name].startswith("工具执行失败") for name in ("write", "bash", "delegate_task"))
            reports.append("High · calc.py:2 · b=0 raises ZeroDivisionError. Validate the denominator.")
            yield StreamEvent("text_delta", text=reports[-1])
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    if entry == "chat":
        class Script:
            commands = iter(["/review calc.py", None, "/exit"])

            async def prompt_async(self, **kwargs):
                return next(self.commands) or kwargs["default"]

        monkeypatch.setattr(chat, "new_prompt", Script)
        await chat.chat(host)
    else:
        state = await AgentSession(host, preset="review").submit("Inspect calc.py")
        assert state.finished and "calc.py:2" in state.messages[-1]["content"]
    assert len(reports) == 1 and snapshot(root) == before


def grants(*roots):
    (Path.home() / ".coding-agent/settings.json").write_text(json.dumps(
        {"memoryProjects": {str(root): True for root in roots}}))


async def confirm(config, command):
    store = SessionStore(config.session_dir)
    sid = store.new_session("project notes", workspace=config.workspace)
    args = dict(config=config, store=store, session_id=sid, temporary=False, state={})
    preview = await manage(command, **args)
    await manage(re.search(r"confirm [a-f0-9]+", preview)[0], **args)


async def test_memory_project_and_revocation(host, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    config = replace(host, enabled_plugins=("builtin.memory",))
    grants(host.workspace, other)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        execute = caps.registry.get("memory").execute
        proposal = await execute(action="save", text="unit suite uses pytest")
        assert proposal.ok and "未写入" in proposal.content
        assert (await execute(action="search")).content == "[]"
    await confirm(config, "propose unit suite uses pytest")
    async with agent.turn([]) as caps:
        execute = caps.registry.get("memory").execute
        assert "pytest" in (await execute(action="search", text="UNIT")).content
        assert "pytest" not in (await execute(action="search", text="absent")).content
    async with agent.turn([], delegated=True) as child:
        assert "memory" not in child.registry.names()
        assert "unit suite uses pytest" not in child.prompt[0]
    second = await AgentBuilder.build(config.for_workspace(other))
    async with second.turn([]) as caps:
        assert "unit suite uses pytest" not in caps.prompt[0]
        assert (await caps.registry.get("memory").execute(action="search")).content == "[]"
    async with agent.turn([]) as caps:
        assert "unit suite uses pytest" in caps.prompt[0]
        grants(other)
        assert not (await caps.registry.get("memory").execute(action="search")).ok
    async with agent.turn([]) as caps:
        assert not caps.registry.names() and "unit suite uses pytest" not in caps.prompt[0]
    grants(host.workspace)
    async with agent.turn([]) as caps:
        proposal = await caps.registry.get("memory").execute(action="forget", text="unit suite uses pytest")
        assert proposal.ok and "未写入" in proposal.content
        assert "pytest" in (await caps.registry.get("memory").execute(action="search")).content
    await confirm(config, "forget unit suite uses pytest")
    async with agent.turn([]) as caps:
        assert "unit suite uses pytest" not in caps.prompt[0]


async def test_memory_actual_request_and_late_revocation(host, monkeypatch):
    grants(host.workspace)
    config = replace(host, enabled_plugins=("builtin.memory",))
    seen = []

    async def model(messages, schemas, **kwargs):
        seen.append(messages[0]["content"])
        if len(seen) == 1:
            yield tool("memory", action="save", text="build with make")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    assert (await app.run_task("remember", config)).finished
    assert (await app.run_task("before confirmation", config)).finished
    assert "build with make" not in seen[-1]
    await confirm(config, "propose build with make")
    assert (await app.run_task("recall", config)).finished
    assert "build with make" in seen[-1]

    def revoke(event):
        if event.kind == "turn_start":
            grants()

    state = await app.run_task("late", config, on_event=revoke)
    assert state.stop_reason == "plugin_denied" and len(seen) == 4
    assert (await app.run_task("after", config)).finished
    assert "build with make" not in seen[-1]


async def test_project_cannot_self_authorize(host):
    project = Path(host.workspace) / ".coding-agent"
    project.mkdir()
    (project / "settings.json").write_text(json.dumps({"memoryProjects": {host.workspace: True}}))
    config = replace(host, trust_project_resources=True, enabled_plugins=("builtin.memory",))
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "memory" not in caps.registry.names()
    with pytest.raises(ValueError):
        dispatch("/review", [], host, None, "already-bound")
