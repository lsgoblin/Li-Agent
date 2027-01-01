"""运行事件的本地错误、取消与通知隔离；不合成模型响应。"""

import asyncio
from dataclasses import replace
from functools import partial

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry
from coding_agent.host.runtime import run_task, resume_task, submit_turn
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


def assert_envelope(events):
    assert events[0].kind == "run_start" and events[-1].kind == "run_end"
    assert len({e.run_id for e in events}) == 1
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert sum(e.kind == "run_end" for e in events) == 1


async def test_overflow_events_and_async_listener_are_persisted(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    events = []
    saved_at_end = []

    async def observe(event):
        await asyncio.sleep(0)
        events.append(event)
        if event.kind == "run_end":
            saved_at_end.append(store.load(event.session_id).stop_reason)

    state = await run_task("task", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path),
                                        context_token_budget=8001), store=store, on_event=observe)
    assert [e.kind for e in events] == ["run_start", "error", "run_end"]
    assert_envelope(events)
    assert all(e.session_id == state.session_id and e.step == 0 for e in events)
    assert events[-1].data["persisted"] and not events[-1].data["finished"]
    assert saved_at_end == ["context_overflow"]


async def test_broken_observer_is_disabled_and_cannot_block_storage(tmp_path, caplog):
    calls = []

    def broken(event):
        calls.append(event)
        raise RuntimeError("private credential-like details")

    store = SessionStore(tmp_path / "sessions")
    state = await run_task("task", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path),
                                        context_token_budget=8001), store=store, on_event=broken)
    assert len(calls) == 1
    assert store.load(state.session_id) == state
    assert "RuntimeError" in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools"])
async def test_rejected_resume_has_no_running_events(reason):
    events = []
    with pytest.raises(ValueError):
        await run("task", stream=partial(stream_chat, api_key="unused"), tools=ToolRegistry(),
                  initial_state=AgentState(messages=[{"role": "user", "content": "task"}],
                                           stop_reason=reason), on_event=events.append)
    assert events == []


async def test_checkpoint_failure_emits_error_without_claiming_saved():
    events = []

    def fail(state):
        raise OSError("disk failure")

    with pytest.raises(OSError):
        await run("task", stream=partial(stream_chat, api_key="unused"), tools=ToolRegistry(),
                  on_checkpoint=fail, on_event=events.append)
    assert_envelope(events)
    assert events[-1].data["stop_reason"] == "checkpoint_error:OSError"
    assert not events[-1].data["persisted"]
    assert not any(e.kind == "turn_start" for e in events)


async def test_cancelled_context_preparation_closes_run_and_saves():
    entered = asyncio.Event()
    saved = []
    events = []

    async def prepare(messages, schemas):
        entered.set()
        await asyncio.Event().wait()

    running = asyncio.create_task(run(
        "task", stream=partial(stream_chat, api_key="unused"), tools=ToolRegistry(),
        prepare_messages=prepare, on_event=events.append,
        on_checkpoint=lambda state: saved.append(replace(state)),
    ))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert_envelope(events)
        assert events[-1].data["stop_reason"] == "cancelled"
        assert events[-1].data["persisted"] and saved[-1].stop_reason == "cancelled"
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_completed_resume_and_submit_forward_events(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    completed = store.load(sid)
    completed.finished, completed.stop_reason = True, "done"
    store.append_step(sid, completed)
    original = (store.root / f"{sid}.jsonl").read_bytes()
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", context_token_budget=8001)
    events = []
    assert await resume_task(sid, config, store=store, on_event=events.append) == completed
    assert [e.kind for e in events] == ["run_start", "run_end"]
    assert (store.root / f"{sid}.jsonl").read_bytes() == original
    more = []
    await submit_turn(sid, "second", config, store=store, on_event=more.append)
    assert_envelope(more)
    assert more[0].run_id != events[0].run_id and more[0].session_id == sid


async def test_cancel_during_before_request_checkpoint_saves_cancellation():
    entered = asyncio.Event()
    saved, events = [], []

    async def checkpoint(state):
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        saved.append(state.stop_reason)

    task = asyncio.create_task(run(
        "task", stream=partial(stream_chat, api_key="unused"), tools=ToolRegistry(),
        on_checkpoint=checkpoint, on_event=events.append,
    ))
    await asyncio.wait_for(entered.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert saved == ["cancelled"]
    assert events[-1].kind == "run_end" and events[-1].data["persisted"]
