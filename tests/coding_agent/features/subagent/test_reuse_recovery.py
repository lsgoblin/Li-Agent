"""第二次委派故意复用第一次的工具调用 ID，按父步数与子轮次核对恢复边界。"""

import asyncio
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent
from agent_core.tools import ToolPersistenceError
from coding_agent.host import runtime as app
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent.api import list_children, stop_child
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


@pytest.fixture(params=[SessionStore, MemorySessionStore])
async def delegated(request, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (Path.home() / ".coding-agent").mkdir(parents=True)
    cfg = configuration(tmp_path)
    store = request.param(cfg.session_dir)
    calls = []

    async def stream(messages, schemas, **_):
        root = user_task(messages)
        prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        calls.append(root)
        if root == "parent" and messages[-1]["role"] == "user":
            if prompt == "parent":
                yield tool("delegate_task", task="child")
            else:
                yield tool("delegate_task", task=prompt, child_session_id=child)
        elif root == "child" and prompt == "approval" and messages[-1]["role"] == "user":
            yield tool("bash", command="echo unsafe > late # rm")
        elif root == "child" and prompt == "effect" and not results(messages):
            yield tool("write", path="effect.txt", content="once")
        else:
            answer = "finished" if root == "parent" else ("FIRST" if prompt == "child" else "SECOND")
            yield StreamEvent("text_delta", text=answer)
            yield StreamEvent("done", finish_reason="stop")
            return
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    parent = state.session_id
    child, = set(store.list_sessions()) - {parent}
    first, = await list_children(store, parent, child)
    assert first["body"] == "FIRST" and first["delivered"] and state.finished
    calls.clear()
    return cfg, store, parent, child, first, calls


async def check_first(store, parent, child, first):
    row, = await list_children(store, parent, child, turn=1)
    for key in ("status", "body", "delivered", "call_id", "step", "evidence", "pending_tools"):
        assert row[key] == first[key]


@pytest.mark.parametrize("mode", ["stop", "revoke", "cancel", "timeout"])
async def test_stop_second_approval_rejects_late_decision(delegated, tmp_path, monkeypatch, mode):
    cfg, store, parent, child, first, calls = delegated
    waiting = asyncio.get_running_loop().create_future()

    async def choose(sid, details):
        waiting.set_result((sid, details["token"]))
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return "approve"  # 迟到的面板选择不能重新启动工具。

    if mode == "timeout":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", 1.5)
    run = asyncio.create_task(app.submit_turn(parent, "approval", cfg, store=store, choose_child_approval=choose))
    try:
        async with asyncio.timeout(8):
            done, _ = await asyncio.wait([run, waiting], return_when=asyncio.FIRST_COMPLETED)
            assert waiting in done and waiting.result()[0] == child
            row, = await list_children(store, parent, child)
            assert row["turn"] == 2 and row["status"] == "waiting_approval" and not row["reusable"]
            await check_first(store, parent, child, first)
            if mode == "revoke":
                (Path.home() / ".coding-agent" / ("STOP-" + parent)).touch()
            elif mode == "stop":
                assert await stop_child(store, parent, child)
            elif mode == "cancel":
                run.cancel()
            if mode in ("stop", "timeout"):
                assert (await run).finished
            else:
                with pytest.raises(asyncio.CancelledError):
                    await run
                with pytest.raises(UncertainSessionError):
                    store.load(parent)
    finally:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)

    with store.claim(parent), store.claim(child):
        assert store.load(child).stop_reason == "cancelled"
    with pytest.raises(ValueError):
        await app.decide_approval(child, waiting.result()[1], "approve", cfg, store=store)
    assert calls.count("child") == 1 and not (tmp_path / "late").exists()
    row, = await list_children(store, parent, child)
    assert row["status"] == ("timed_out" if mode == "timeout" else "cancelled")
    assert row["delivered"] == (mode in ("stop", "timeout")) and not row["reusable"]
    await check_first(store, parent, child, first)


async def test_pending_second_write_cannot_resume_or_deliver(delegated, monkeypatch, tmp_path):
    cfg, store, parent, child, first, calls = delegated
    record = Security.record

    async def interrupt(self, kind, source, phase, request=None):
        if source == "write" and phase == "success":
            raise asyncio.CancelledError
        return await record(self, kind, source, phase, request)

    monkeypatch.setattr(Security, "record", interrupt)
    with pytest.raises(asyncio.CancelledError):
        await app.submit_turn(parent, "effect", cfg, store=store, choose_child_approval=unexpected_approval)
    target = tmp_path / "effect.txt"
    assert target.read_text() == "once"
    target.write_text("manual edit")
    for sid in (child, parent):
        with pytest.raises(UncertainSessionError):
            await app.resume_task(sid, cfg, store=store)
    with pytest.raises(ValueError):
        await app.deliver_child(parent, child, cfg, store=store)
    row, = await list_children(store, parent, child)
    assert row["turn"] == 2 and not row["delivered"] and not row["reusable"]
    assert row["pending_tools"] == ["write"] and row["stop_reason"] == "interrupted_tools"
    assert calls == ["parent", "child"] and target.read_text() == "manual edit"
    await check_first(store, parent, child, first)


@pytest.mark.parametrize("written", [False, True])
async def test_child_turn_write_failure_never_delivers_first_answer(delegated, monkeypatch, written):
    cfg, store, parent, child, first, calls = delegated
    original = store.append_step

    def fail_child_append(sid, state, **kwargs):
        if sid == child and kwargs.get("delegation_call"):
            if written:
                original(sid, state, **kwargs)
            raise OSError("第二轮落盘状态未知")
        original(sid, state, **kwargs)

    monkeypatch.setattr(store, "append_step", fail_child_append)
    with pytest.raises(ToolPersistenceError):
        await app.submit_turn(parent, "next", cfg, store=store, choose_child_approval=unexpected_approval)
    monkeypatch.setattr(store, "append_step", original)
    if type(store) is SessionStore:
        store = SessionStore(cfg.session_dir)
    with pytest.raises(ValueError):
        await app.deliver_child(parent, child, cfg, store=store)
    assert calls == ["parent"] and store.pending(parent)
    assert len(results(store.snapshot(parent).state.messages)) == 1
    await check_first(store, parent, child, first)
    if not written:
        assert store.load(child).messages[-1]["content"] == "FIRST"
        return
    assert (await app.resume_task(child, cfg, store=store)).finished
    assert await app.deliver_child(parent, child, cfg, store=store)
    assert "SECOND" in results(store.load(parent).messages)[1] and calls == ["parent", "child"]


async def test_direct_followup_with_identical_text_cannot_replace_pending_turn(delegated):
    cfg, store, parent, child, first, calls = delegated

    def interrupt(event):
        if event.kind == "tool_end":
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await app.submit_turn(parent, "next", cfg, store=store, on_event=interrupt,
                              choose_child_approval=unexpected_approval)
    pending = store.pending(parent)
    assert pending and store.load(child).messages[-1]["content"] == "SECOND"
    # 手动打开子会话后重复提问，问题和答案都与未交付的委派相同，调用归属已经变化。
    direct = await app.submit_turn(child, "next", cfg, store=store)
    assert direct.finished and direct.messages[-1]["content"] == "SECOND"
    with pytest.raises(ValueError):
        await app.deliver_child(parent, child, cfg, store=store)
    assert store.pending(parent) == pending and calls == ["parent", "child", "child"]
    await check_first(store, parent, child, first)


@pytest.mark.parametrize("point", ["before_result", "before_checkpoint"])
async def test_deliver_only_the_second_result_once(delegated, tmp_path, monkeypatch, point):
    cfg, store, parent, child, first, calls = delegated
    original = store.record_delegation

    def record(*args, **kwargs):
        if point == "before_result" and "result" in kwargs:
            raise asyncio.CancelledError
        original(*args, **kwargs)

    def interrupt(event):
        if event.kind == "tool_end" and point == "before_checkpoint":
            raise asyncio.CancelledError

    monkeypatch.setattr(store, "record_delegation", record)
    with pytest.raises(asyncio.CancelledError):
        await app.submit_turn(parent, "effect", cfg, store=store, on_event=interrupt,
                              choose_child_approval=unexpected_approval)
    monkeypatch.setattr(store, "record_delegation", original)
    if type(store) is SessionStore:
        store = SessionStore(cfg.session_dir)
    target = tmp_path / "effect.txt"
    assert target.read_text() == "once"
    target.write_text("manual edit")
    state = store.load(child)
    assert state.finished and state.messages[-1]["content"] == "SECOND"
    row, = await list_children(store, parent, child)
    assert row["turn"] == 2 and row["step"] > first["step"] and row["call_id"] == first["call_id"]
    assert not row["delivered"] and not row["reusable"]
    await check_first(store, parent, child, first)
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    assert await app.deliver_child(parent, child, cfg, store=store)
    assert not await app.deliver_child(parent, child, cfg, store=store)
    assert calls == ["parent", "child", "child"]
    restored = await app.resume_task(parent, cfg, store=store, choose_child_approval=unexpected_approval)
    first_msg, second_msg = results(restored.messages)
    assert "FIRST" in first_msg and "FIRST" not in second_msg and "SECOND" in second_msg
    assert restored.finished and calls == ["parent", "child", "child", "parent"]
    assert store.load(child) == state and target.read_text() == "manual edit"
    row, = await list_children(store, parent, child)
    assert row["body"] == "SECOND" and row["delivered"] and row["reusable"]
    await check_first(store, parent, child, first)
