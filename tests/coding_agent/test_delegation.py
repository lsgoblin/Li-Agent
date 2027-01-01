"""Chat 委派的独立会话、取消和权限回归。"""

import asyncio
import json
import os
from io import StringIO

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def tool(name, **arguments):
    return StreamEvent("tool_call", tool_call_id="call-" + name, tool_name=name,
                       tool_args_raw=json.dumps(arguments))


def user_task(messages):
    return next(message["content"] for message in messages if message["role"] == "user")


def results(messages):
    return [message["content"] for message in messages if message["role"] == "tool"]


def configuration(workspace):
    return Config(base_url="http://127.0.0.1:1", api_key="unused", model="local-model",
                  workspace=str(workspace), session_dir=str(workspace / "sessions"), use_summary=False)


async def unexpected_approval(*_):
    pytest.fail("本子任务不应要求审批")


@pytest.mark.parametrize("full_screen", [False, True])
async def test_chat_lists_and_stops_only_the_active_child(tmp_path, monkeypatch, full_screen):
    cfg = configuration(tmp_path)
    store = SessionStore(cfg.session_dir)
    monkeypatch.setenv("TERM", "xterm-256color")
    screen, scrollback = StringIO(), StringIO()
    monkeypatch.setattr(cli, "console", Console(file=scrollback, width=120, force_terminal=True, color_system=None))
    output = Vt100_Output(screen, lambda: Size(rows=32, columns=120), term="xterm-256color", enable_cpr=False)
    ready, closed = asyncio.Event(), asyncio.Event()

    async def stream(messages, schemas, **_):
        if user_task(messages) == "child":
            try:
                ready.set()
                await asyncio.Future()
            finally:
                closed.set()
        elif not results(messages):
            yield tool("delegate_task", task="child")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="parent_completed")
            yield StreamEvent("done", finish_reason="stop")

    async def shown(text):
        async with asyncio.timeout(6):
            while text not in screen.getvalue() and text not in scrollback.getvalue():
                await asyncio.sleep(.02)

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        chat = asyncio.create_task(cli.chat(cfg, full_screen=full_screen))
        try:
            pipe.send_text("parent\r")
            await asyncio.wait_for(ready.wait(), 6)
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            pipe.send_text("/subagents\r")
            await shown("未交付")
            pipe.send_text(f"/subagents stop {child}\r")
            await shown("parent_completed")
            assert closed.is_set()
            pipe.send_text(f"/subagents {child}\r")
            await shown("停止原因 cancelled")
            pipe.send_text("/exit\r")
            await asyncio.wait_for(chat, 5)
            assert store.load(parent).finished and store.load(child).stop_reason == "cancelled"
        finally:
            chat.cancel()
            await asyncio.gather(chat, return_exceptions=True)


@pytest.mark.parametrize("store_type", (SessionStore, MemorySessionStore))
async def test_delegation_uses_isolated_session_and_returns_actual_tool_output(tmp_path, monkeypatch, store_type):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "README.md").write_text("run uv sync", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside marker", encoding="utf-8")
    config = configuration(workspace)
    store = store_type(config.session_dir)
    events = []

    async def stream(messages, schemas, *, model, **_):
        names = {schema["function"]["name"] for schema in schemas}
        history = results(messages)
        assert model == "local-model"
        if user_task(messages) == "检查 README，父会话私有信息":
            assert "delegate_task" in names
            if not history:
                yield tool("delegate_task", task="只读检查 README")
                yield StreamEvent("done", finish_reason="tool_calls")
                return
            assert "run uv sync" in history[-1]
            yield StreamEvent("text_delta", text="启动步骤为 run uv sync")
        else:
            assert user_task(messages) == "只读检查 README"
            assert "父会话私有信息" not in str(messages)
            assert "delegate_task" not in names
            if not history:
                yield tool("read", path="../outside.txt")
                yield StreamEvent("done", finish_reason="tool_calls")
                return
            assert history[0].startswith("工具执行失败：") and "outside marker" not in history[0]
            if len(history) == 1:
                yield tool("read", path="README.md")
                yield StreamEvent("done", finish_reason="tool_calls")
                return
            yield StreamEvent("text_delta", text=history[-1])
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("检查 README，父会话私有信息", config, store=store,
                               choose_child_approval=unexpected_approval, on_event=events.append)
    child, = set(store.list_sessions()) - {state.session_id}
    assert store.describe(child)["parent_session_id"] == store.delegated_from(child) == state.session_id
    assert store.workspace(child) == str(workspace) and store.selected_model(child) == config.model
    assert store.load(child).finished and state.finished
    assert store.load(child).messages[-1]["content"] == "1: run uv sync"
    assert state.messages[-1]["content"] == "启动步骤为 run uv sync"
    assert [event.data["result"].meta["delegation_status"] for event in events
            if event.kind in {"tool_update", "tool_end"}] == ["running", "done"]
    assert all(event.session_id == state.session_id for event in events)


@pytest.mark.parametrize("full_screen", [False, True])
async def test_chat_direct_child_messages_and_history(tmp_path, monkeypatch, full_screen):
    cfg = configuration(tmp_path)
    store = SessionStore(cfg.session_dir)
    monkeypatch.setenv("TERM", "xterm-256color")
    screen, scrollback = StringIO(), StringIO()
    monkeypatch.setattr(cli, "console", Console(file=scrollback, width=140, force_terminal=True, color_system=None))
    output = Vt100_Output(screen, lambda: Size(rows=45, columns=140), term="xterm-256color", enable_cpr=False)
    ready, proceed = asyncio.Event(), asyncio.Event()
    requests = []

    async def stream(messages, schemas, **_):
        prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        requests.append(prompt)
        if user_task(messages) == "parent" and not results(messages):
            yield tool("delegate_task", task="original")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        if prompt == "original":
            ready.set()
            await proceed.wait()
        yield StreamEvent("text_delta", text="answer_" + prompt)
        yield StreamEvent("done", finish_reason="stop")

    async def shown(text):
        async with asyncio.timeout(7):
            while text not in screen.getvalue() and text not in scrollback.getvalue():
                await asyncio.sleep(.02)

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        chat = asyncio.create_task(cli.chat(cfg, full_screen=full_screen))
        try:
            pipe.send_text("parent\r")
            await asyncio.wait_for(ready.wait(), 6)
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            pipe.send_text(f"/subagents steer {child} change\r")
            await shown("已排队调整子任务")
            pipe.send_text(f"/subagents follow {child} next\r")
            await shown("子任务追问已排队")
            proceed.set()
            await shown("answer_next")
            pipe.send_text(f"/subagents send {child} last  question\r")
            await shown("answer_last")
            pipe.send_text(f"/subagents turn {child} 1\r")
            await shown("第 1/3 轮")
            pipe.send_text("/exit\r")
            await asyncio.wait_for(chat, 6)
            assert requests == ["parent", "original", "change", "parent", "next", "last  question"]
            assert store.load(parent).finished and store.load(child).finished
            assert store.load(child).messages[-1]["content"] == "answer_last  question"
        finally:
            chat.cancel()
            await asyncio.gather(chat, return_exceptions=True)


@pytest.mark.parametrize("outcome", ("failed", "timed_out", "cancelled"))
async def test_delegation_failure_timeout_and_parent_stop(tmp_path, monkeypatch, outcome):
    config = configuration(tmp_path)
    store = SessionStore(config.session_dir)
    started = asyncio.Event()
    closed = asyncio.Event()
    events = []

    async def stream(messages, schemas, **_):
        if user_task(messages) == "子任务":
            if outcome == "failed":
                yield StreamEvent("done", finish_reason="length")
                return
            started.set()
            try:
                await asyncio.Future()
            finally:
                closed.set()
            return
        if not results(messages):
            yield tool("delegate_task", task="子任务")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            text = results(messages)[-1]
            assert ("超时" if outcome == "timed_out" else "model_length") in text
            yield StreamEvent("text_delta", text="已处理子任务结果")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if outcome == "timed_out":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", 0.5)
    turn = asyncio.create_task(app.run_task("主任务", config, store=store, on_event=events.append,
                                            choose_child_approval=unexpected_approval))
    if outcome == "cancelled":
        await asyncio.wait_for(started.wait(), 5)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
        with pytest.raises(UncertainSessionError):
            store.load(events[0].session_id)
    else:
        assert (await asyncio.wait_for(turn, 5)).finished
    parent = events[0].session_id
    child, = set(store.list_sessions()) - {parent}
    with store.claim(child):
        assert store.load(child).stop_reason == ("model_length" if outcome == "failed" else "cancelled")
    assert closed.is_set() == (outcome != "failed")
    assert any(event.data.get("result") and event.data["result"].meta.get("delegation_status") == outcome
               for event in events)


@pytest.mark.skipif(os.name == "nt", reason="使用 POSIX 进程号检查 Bash 清理")
async def test_stopping_parent_terminates_the_child_bash_process(tmp_path, monkeypatch):
    config = configuration(tmp_path)
    store = SessionStore(config.session_dir)
    pid_file = tmp_path / "active.pid"

    async def stream(messages, schemas, **_):
        if user_task(messages) == "主任务":
            yield tool("delegate_task", task="子任务")
        else:
            yield tool("bash", command='printf "%s" "$$" > active.pid; while :; do sleep 1; done')
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    turn = asyncio.create_task(app.run_task("主任务", config, store=store, choose_child_approval=unexpected_approval))
    try:
        async with asyncio.timeout(5):
            while not pid_file.exists() or not pid_file.stat().st_size:
                await asyncio.sleep(0.02)
        pid = int(pid_file.read_text())
        os.kill(pid, 0)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(turn, 5)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        child, = [sid for sid in store.list_sessions() if store.delegated_from(sid)]
        with store.claim(child), pytest.raises(UncertainSessionError):
            store.load(child)
    finally:
        if not turn.done():
            turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)


@pytest.mark.parametrize(("full_screen", "choice"), [
    (False, "approve"), (True, "reject"), (True, "stop"), (False, "timeout"), (True, "child_stop"),
])
async def test_chat_uses_current_terminal_for_child_approval(tmp_path, monkeypatch, full_screen, choice):
    config = configuration(tmp_path)
    store = SessionStore(config.session_dir)
    monkeypatch.setenv("TERM", "xterm-256color")
    scrollback, screen = StringIO(), StringIO()
    monkeypatch.setattr(cli, "console", Console(file=scrollback, width=100, force_terminal=True, color_system=None))
    output = Vt100_Output(screen, lambda: Size(rows=28, columns=100), term="xterm-256color", enable_cpr=False)
    marker = tmp_path / "approved.txt"
    command = "printf approved > approved.txt # rm"

    async def stream(messages, schemas, **_):
        history = results(messages)
        assert ("assigned task" in messages[0]["content"]) == (user_task(messages) == "需要审批的子任务")
        if user_task(messages) == "主任务" and not history:
            yield tool("delegate_task", task="需要审批的子任务")
            yield StreamEvent("done", finish_reason="tool_calls")
        elif user_task(messages) == "需要审批的子任务" and not history:
            yield tool("bash", command=command)
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="审批路径已完成")
            yield StreamEvent("done", finish_reason="stop")

    async def find_text(text):
        async with asyncio.timeout(8):
            while text not in screen.getvalue() and text not in scrollback.getvalue():
                await asyncio.sleep(0.02)

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if choice == "timeout":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", 1)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        turn = asyncio.create_task(cli.chat(config, full_screen=full_screen))
        try:
            pipe.send_text("主任务\r")
            await find_text("等待审批 · Bash")
            await find_text(command)
            assert not marker.exists()
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            assert store.load(child).stop_reason == "requires_approval"
            assert store.pending(parent) is not None
            if choice != "timeout":
                pipe.send_text({"approve": "\x1b[A\r", "reject": "\x1b[B\r", "stop": "\x03", "child_stop": "\x18"}[choice])
            if choice in ("stop", "timeout", "child_stop"):
                await find_text({"stop": "已停止当前任务", "timeout": "子 Agent 超时",
                                 "child_stop": "审批路径已完成"}[choice])
                assert store.load(child).stop_reason == "cancelled"
                with pytest.raises(ValueError):
                    await app.approval_details(child, config, store=store)
            else:
                await find_text("审批路径已完成")
                assert store.load(child).finished
            if choice != "stop":
                async with asyncio.timeout(5):
                    while not store.load(parent, allow_pending=True).finished:
                        await asyncio.sleep(0.02)
                if choice == "timeout":
                    assert "子 Agent 超时" in results(store.load(parent).messages)[-1]
                if choice == "child_stop":
                    assert "已单独停止" in results(store.load(parent).messages)[-1]
            assert marker.exists() == (choice == "approve")
            pipe.send_text("/exit\r")
            await asyncio.wait_for(turn, 5)
        finally:
            if not turn.done():
                turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
