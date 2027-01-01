"""Python SDK exercises the real application with harmless synthetic model streams."""

import asyncio
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore
from coding_agent.sdk import AgentSession, AgentState, Config, RunEvent


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return Config(
        api_key="synthetic", base_url="http://127.0.0.1:1", model="local-stub",
        workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"), use_summary=False,
    )


async def test_create_follow_up_and_resume_with_isolated_subscriptions(config, monkeypatch, caplog):
    calls = 0

    async def model(*args, **kwargs):
        nonlocal calls
        calls += 1
        yield StreamEvent("text_delta", text=f"answer {calls}")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    session = AgentSession(replace(config, session_dir="sessions"))
    events = []
    broken_events = []

    def broken(event):
        broken_events.append(event.kind)
        event.data["turn_start_step"] = -1
        raise RuntimeError("private synthetic subscriber details")

    async def collect(event):
        assert session.session_id == event.session_id
        events.append(event)

    session.subscribe(broken)
    unsubscribe = session.subscribe(collect)
    first = await session.submit("first")
    assert isinstance(first, AgentState) and first.finished
    assert first.session_id == session.session_id
    assert all(isinstance(event, RunEvent) for event in events)
    assert events[0].kind == "run_start" and events[-1].kind == "run_end"
    assert events[0].data["turn_start_step"] == 0
    assert {event.session_id for event in events} == {session.session_id}
    assert len({event.run_id for event in events}) == 1
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert events[-1].data["persisted"]
    assert broken_events == ["run_start"]
    assert "private synthetic subscriber details" not in caplog.text
    assert "RuntimeError" in caplog.text

    unsubscribe()
    unsubscribe()
    count = len(events)
    other_directory = Path(config.workspace) / "other"
    other_directory.mkdir()
    monkeypatch.chdir(other_directory)
    second = await session.submit("follow up")
    assert len(events) == count and second.finished
    assert second.session_id == first.session_id
    assert [m["content"] for m in second.messages if m["role"] == "user"] == ["first", "follow up"]

    reopened = AgentSession(config, session_id=first.session_id)
    resumed_events = []
    reopened.subscribe(resumed_events.append)
    assert await reopened.resume() == second
    assert calls == 2
    assert [event.kind for event in resumed_events] == ["run_start", "run_end"]
    assert await app.resume_task(second.session_id, config) == second
    assert calls == 2


async def test_invalid_inputs_and_model_failure_are_explainable(config, monkeypatch):
    calls = 0

    async def failing_model(*args, **kwargs):
        nonlocal calls
        calls += 1
        yield StreamEvent("text_delta", text="partial synthetic response")
        raise RuntimeError("synthetic stream error")

    monkeypatch.setattr(app.requests, "stream_chat", failing_model)
    session = AgentSession(config)
    with pytest.raises(ValueError, match="非空字符串"):
        await session.submit("   ")
    with pytest.raises(ValueError, match="session_id"):
        await session.resume()
    with pytest.raises(FileNotFoundError, match="会话不存在"):
        await AgentSession(config, session_id="a" * 32).resume()
    assert session.session_id is None and calls == 0

    events = []
    session.subscribe(events.append)
    result = await session.submit("failing run")
    assert not result.finished and result.stop_reason == "model_error:RuntimeError"
    assert calls == 1 and session.session_id == result.session_id
    assert events[-2].kind == "error" and events[-1].kind == "run_end"
    assert events[-1].data["persisted"]
    store = SessionStore(config.session_dir)
    with store.claim(session.session_id):
        assert store.load(session.session_id) == result


async def test_cancel_waits_for_stream_and_lock_then_session_can_resume(config, monkeypatch):
    streaming = asyncio.Event()
    stream_closed = asyncio.Event()
    calls = 0

    async def model(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            try:
                yield StreamEvent("text_delta", text="partial")
                streaming.set()
                await asyncio.Future()
            finally:
                stream_closed.set()
        yield StreamEvent("text_delta", text="complete")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    session = AgentSession(config)
    events = []
    session.subscribe(events.append)
    running = asyncio.create_task(session.submit("start"))
    try:
        await asyncio.wait_for(streaming.wait(), 5)
        assert session.session_id is not None
        with pytest.raises(RuntimeError, match="已有活动运行"):
            await session.submit("overlap")
        other = AgentSession(config, session_id=session.session_id)
        with pytest.raises(RuntimeError, match="另一个进程"):
            await other.resume()
        assert session.cancel()
        assert not session.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, 5)
        assert stream_closed.is_set() and not session.cancel()
        assert events[-1].data["stop_reason"] == "cancelled" and events[-1].data["persisted"]
        with pytest.raises(ValueError, match="cancelled"):
            await session.submit("premature follow-up")
        assert (await other.resume()).finished
        assert (await session.submit("valid follow-up")).finished
        assert calls == 3
    finally:
        session.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_repeated_caller_cancellation_waits_for_session_creation(config, monkeypatch):
    saved = Event()
    release = Event()
    create = SessionStore.new_session

    def blocked_create(self, *args, **kwargs):
        session_id = create(self, *args, **kwargs)
        saved.set()
        if not release.wait(5):
            raise TimeoutError("test session creation gate")
        return session_id

    async def model(*args, **kwargs):
        pytest.fail("cancelling during session creation must not call the model")
        yield

    monkeypatch.setattr(SessionStore, "new_session", blocked_create)
    monkeypatch.setattr(app.requests, "stream_chat", model)
    session = AgentSession(config)
    events = []
    session.subscribe(events.append)
    running = asyncio.create_task(session.submit("cancel during creation"))
    try:
        assert await asyncio.to_thread(saved.wait, 5)
        running.cancel()
        await asyncio.sleep(0)
        running.cancel()
        await asyncio.sleep(0)
        assert not running.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, 5)
        store = SessionStore(config.session_dir)
        assert session.session_id and store.list_sessions() == [session.session_id]
        with store.claim(session.session_id):
            assert store.load(session.session_id).messages[0]["content"] == "cancel during creation"
        assert events == [] and not session.cancel()
    finally:
        release.set()
        await asyncio.gather(running, return_exceptions=True)
