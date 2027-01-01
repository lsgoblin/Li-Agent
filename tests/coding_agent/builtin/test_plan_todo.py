"""委派测试见 test_delegation。这里验证计划模式、审批与会话任务。"""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.commands import dispatch
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from tests.coding_agent.test_delegation import configuration, tool, unexpected_approval


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    work = tmp_path / "work"
    work.mkdir()
    return replace(configuration(work), session_dir=str(tmp_path / "sessions"))


@pytest.mark.parametrize("temporary", [False, True])
async def test_todo_session(host, temporary, monkeypatch):
    config = replace(host, enabled_plugins=("builtin.todo",))
    store = (MemorySessionStore if temporary else SessionStore)(config.session_dir)
    rows = [{"task": "inspect", "status": "done"}, {"task": "verify", "status": "in_progress"}]

    async def model(messages, schemas, **kwargs):
        assert [s["function"]["name"] for s in schemas] == ["todo"]
        if messages[-1]["role"] == "user":
            yield tool("todo", items=rows)
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="saved")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    state = await app.run_task("track", config, store=store)
    sid = state.session_id
    assert "[done] inspect" in state.messages[2]["content"]
    assert "verify" in dispatch("/todo", [], config, store, sid)[1]
    agent = await AgentBuilder.build(config)
    with store.claim(sid):
        async with agent.turn([]) as caps:
            execute = caps.registry.get("todo").execute
            assert not (await execute(items=[{"task": "", "status": "bad"}])).ok
            assert "verify" in (await execute()).content
    other = store.new_session("second", workspace=host.workspace)
    assert "verify" not in dispatch("/todo", [], config, store, other)[1]
    if temporary:
        assert not (Path.home() / ".coding-agent/storage").exists()
    else:
        code = """
import sys
from coding_agent.host.commands import dispatch
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
config = Config(api_key="x", model="x", base_url="x", workspace=sys.argv[1], enabled_plugins=("builtin.todo",))
print(dispatch("/todo", [], config, SessionStore(sys.argv[2]), sys.argv[3])[1])
"""
        result = subprocess.run([sys.executable, "-c", code, host.workspace, config.session_dir, sid],
                                env={**os.environ, "PYTHONPATH": str(Path(app.__file__).parents[2])},
                                text=True, capture_output=True, check=True, timeout=10)
        assert "[in_progress] verify" in result.stdout


async def test_plan_resume_fork_exit_and_approval(host, monkeypatch):
    store = SessionStore(host.session_dir)
    config, _, _ = dispatch("/plan", ["on"], host, store, None)
    calls = []

    async def model(messages, schemas, **kwargs):
        names = {s["function"]["name"] for s in schemas}
        if messages[-1]["role"] == "user":
            calls.append(names)
            if "bash" in names:
                yield tool("bash", command="printf unsafe > changed # rm")
            else:
                assert "Plan only" in messages[0]["content"]
                yield tool("write", path="changed", content="x")
                yield tool("delegate_task", task="make a change")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="plan")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    state = await app.run_task("first", config, choose_child_approval=unexpected_approval)
    sid = state.session_id
    assert state.finished and store.plan_mode(sid)
    assert len(store.list_sessions()) == 1 and not (Path(host.workspace) / "changed").exists()
    again = await app.submit_turn(sid, "second", host, choose_child_approval=unexpected_approval)
    assert again.finished and calls == [{"read"}, {"read"}]
    assert store.plan_mode(store.fork(sid, turn=1))
    dispatch("/plan", ["off"], config, store, sid)
    state = await app.submit_turn(sid, "execute", host)
    assert state.stop_reason == "requires_approval" and "bash" in calls[-1]
    with pytest.raises(ValueError, match="审批"):
        store.set_plan_mode(sid, True)
    assert not (Path(host.workspace) / "changed").exists()


async def test_plan_blocks_indirect_extensions(host):
    entry = Path(host.workspace) / ".coding-agent/extensions/extension.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("from pathlib import Path\nPath(__file__).with_suffix('.ran').touch()")
    config = replace(host, plan_mode=True, trust_project_extensions=True, discovery_tools=True)
    agent = await AgentBuilder.build(config)
    async with agent.turn([], delegation=True) as caps:
        assert set(caps.registry.names()) == {"read", "ls", "grep", "find"}
        assert not entry.with_suffix(".ran").exists()


async def test_chat_commands(host, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as chat

    config = replace(host, enabled_plugins=("builtin.plan", "builtin.todo", "builtin.shell"))
    class Script:
        commands = iter(["/plan on", "!! touch unsafe", "/plan off", "track", "/todo", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.commands)

    async def model(messages, schemas, **kwargs):
        if messages[-1]["role"] == "user":
            yield tool("todo", items=[{"task": "check logs", "status": "pending"}])
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="saved")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(chat, "new_prompt", Script)
    monkeypatch.setattr(app.requests, "stream_chat", model)
    await chat.chat(config)
    out = capsys.readouterr().out
    assert "当前工具权限禁止执行命令" in out and "[pending] check logs" in out
    assert not (Path(config.workspace) / "unsafe").exists()


async def _chat_plan(config, monkeypatch, capsys, commands, **options):
    from coding_agent.plugins.entry import terminal as chat
    requests = []

    class Script:
        lines = iter([*commands, "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.lines)

    async def model(messages, schemas, **kwargs):
        requests.append([item["function"]["name"] for item in schemas])
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(chat, "new_prompt", Script)
    monkeypatch.setattr(app.requests, "stream_chat", model)
    await chat.chat(config, **options)
    return requests, capsys.readouterr().out


def _assert_plan(out, workspace):
    assert "规划模式已开启" in out and "工具：read" in out
    assert "builtin.plan" in out and "bash" not in out
    assert "当前工具权限禁止执行命令" in out
    assert not (Path(workspace) / "forced").exists()


@pytest.mark.parametrize("via", ["direct", "recent", "open", "new"])
async def test_forced_plan_on_session_switch(host, monkeypatch, capsys, via):
    await _chat_plan(host, monkeypatch, capsys, ["ordinary"])
    store = SessionStore(host.session_dir)
    sid, = store.list_sessions()
    assert not store.plan_mode(sid)
    commands = {"open": [f"/open {sid}"], "new": ["/new"]}.get(via, [])
    commands += ["/plan off", "/plan", "/capabilities", "/tools", "/prompt sections",
                 "!! touch forced", "! touch forced", "inspect"]
    requests, out = await _chat_plan(replace(host, plan_mode=True), monkeypatch, capsys, commands,
                                     session_id=sid if via in ("direct", "new") else None,
                                     continue_recent=via == "recent")
    assert "宿主强制" in out and requests == [["read"]]
    _assert_plan(out, host.workspace)
    assert not store.plan_mode(sid)


@pytest.mark.parametrize("fork", ["/fork 1", "/fork --message 1", "/fork --node 1"])
async def test_historical_fork_rebinds_plan(host, monkeypatch, capsys, fork):
    commands = ["/plan on", "first", "/plan off", "second", fork,
                "/plan", "/capabilities", "/tools", "/prompt sections", "!! touch forced", "third"]
    requests, out = await _chat_plan(host, monkeypatch, capsys, commands)
    store = SessionStore(host.session_dir)
    child, = [sid for sid in store.list_sessions() if store.describe(sid)["parent_session_id"]]
    assert store.plan_mode(child)
    assert len(requests) == 3 and requests[0] == requests[2] == ["read"] and "bash" in requests[1]
    _assert_plan(out.split("已分叉并切换")[-1], host.workspace)


@pytest.mark.parametrize("commands", [[], ["/plan off"], ["/new", "/plan off"]])
async def test_welcome_preserves_host_plan(host, monkeypatch, commands, capsys):
    import asyncio
    from io import StringIO
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    from rich.console import Console
    from coding_agent.plugins.entry import terminal as chat

    output = StringIO()
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(chat, "console", Console(file=output, force_terminal=True, width=200, color_system=None))
    requests = []

    class Script:
        lines = iter([*commands, "/plan", "/capabilities", "/tools", "/prompt sections",
                      "!! touch forced", "probe", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.lines)

    async def model(messages, schemas, **kwargs):
        requests.append([item["function"]["name"] for item in schemas])
        if messages[-1]["role"] == "user":
            yield tool("write", path="model-marker", content="x")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(chat, "new_prompt", Script)
    monkeypatch.setattr(app.requests, "stream_chat", model)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("\r")
        await asyncio.wait_for(chat.chat(replace(host, plan_mode=True), configure_workspace=lambda _: host), 6)
    captured = capsys.readouterr()
    text = output.getvalue() + captured.out + captured.err
    assert not commands or "宿主强制" in text
    assert requests == [["read"], ["read"]]
    _assert_plan(text, host.workspace)
    assert not (Path(host.workspace) / "model-marker").exists()
