"""在委派日志与实际工具的边界主动中止，核对重放和锁。"""

import asyncio
from threading import Event

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent.api import list_children, stop_child
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


@pytest.mark.parametrize("mode", ["parent", "single", "timeout"])
async def test_cancelled_stream_cannot_submit_late_tool(tmp_path, monkeypatch, mode):
    cfg = configuration(tmp_path)
    store = SessionStore(cfg.session_dir)
    started, closed = asyncio.Event(), asyncio.Event()
    requests = []

    async def stream(messages, schemas, **_):
        name = user_task(messages)
        requests.append(name)
        if results(messages):
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")
            return
        if name == "parent":
            yield tool("delegate_task", task="child")
        else:
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                yield tool("write", path="late", content="late")
            finally:
                closed.set()
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if mode == "timeout":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", .8)
    turn = asyncio.create_task(app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval))
    try:
        async with asyncio.timeout(6):
            await started.wait()
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            if mode == "parent":
                turn.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await turn
            else:
                if mode == "single":
                    assert await stop_child(store, parent, child)
                assert (await turn).finished
            assert closed.is_set() and not (tmp_path / "late").exists()
            assert requests.count("child") == 1 and store.load(child).stop_reason == "cancelled"
            assert store.metrics(child)[-1]["outcome"] == "cancelled"
    finally:
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)


@pytest.mark.parametrize("storage", (SessionStore, MemorySessionStore))
@pytest.mark.parametrize("point", ("pending", "effect", "checkpoint"))
async def test_cancel_at_tool_boundary(tmp_path, monkeypatch, storage, point):
    cfg = configuration(tmp_path)
    store = storage(cfg.session_dir)
    entered, release = Event(), Event()
    requests, stops = [], []
    begin, append, record = store.begin_tools, store.append_step, Security.record

    def pause():
        entered.set()
        assert release.wait(8)

    def begin_tools(sid, state):
        begin(sid, state)
        if point == "pending" and store.delegated_from(sid):
            pause()

    def checkpoint(sid, state):
        if store.delegated_from(sid):
            if state.stop_reason == "cancelled":
                stops.append(sid)
            elif point == "checkpoint" and state.messages[-1]["role"] == "tool":
                pause()
        append(sid, state)

    async def audit(self, kind, source, phase, request=None):
        if point == "effect" and source == "write" and phase == "success":
            entered.set()
            await asyncio.Future()
        return await record(self, kind, source, phase, request)

    async def stream(messages, schemas, **_):
        task = user_task(messages)
        requests.append(task)
        if task == "parent":
            yield tool("delegate_task", task="child")
        else:
            yield tool("write", path="effect", content="once")
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(store, "begin_tools", begin_tools)
    monkeypatch.setattr(store, "append_step", checkpoint)
    monkeypatch.setattr(Security, "record", audit)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    run = asyncio.create_task(app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
        assert store.pending(child) and store.pending(parent)
        assert (tmp_path / "effect").exists() == (point != "pending")
        run.cancel()
        await asyncio.sleep(0)
        run.cancel()
        if point != "effect":
            assert not (await asyncio.wait([run], timeout=.05))[0]
            for sid in (parent, child):
                with pytest.raises(RuntimeError), store.claim(sid):
                    pytest.fail("在途写入尚未完成")
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run, 5)
        for sid in (parent, child):
            with store.claim(sid):
                assert store.pending(sid) is not None or (sid == child and point == "checkpoint")
            if store.pending(sid):
                with pytest.raises(UncertainSessionError):
                    await app.resume_task(sid, cfg, store=store)
        if point == "checkpoint":
            state = store.load(child)
            assert stops == [child] and state.stop_reason == "cancelled"
            assert [m["tool_call_id"] for m in state.messages if m["role"] == "tool"] == ["call-write"]
        else:
            assert not stops
            row, = await list_children(store, parent, child)
            assert row["pending_tools"] == ["write"] and row["stop_reason"] == "interrupted_tools"
        with pytest.raises(ValueError, match="禁止补交"):
            await app.deliver_child(parent, child, cfg, store=store)
        assert store.pending(parent)
        assert requests == ["parent", "child"]
    finally:
        release.set()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
