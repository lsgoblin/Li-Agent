"""保存的摘要、完成状态、工作区和续跑边界。"""

from dataclasses import asdict
import asyncio
import threading

import pytest

from agent_core.state import AgentState
from coding_agent.app import resume_task, run_task
from coding_agent.config import Config
from coding_agent.core.session import SessionStore


async def test_initial_overflow_is_persisted_with_workspace(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), context_token_budget=8001)
    state = await run_task("task", config, store=store)
    assert state.step == 0 and state.stop_reason == "context_overflow"
    assert asdict(store.load(state.session_id)) == asdict(state)
    assert store.workspace(state.session_id) == str(tmp_path.resolve())


async def test_completed_resume_preserves_summary_cost_and_jsonl(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    saved = AgentState(messages=[{"role": "user", "content": "task"},
                                 {"role": "assistant", "content": "old"},
                                 {"role": "assistant", "content": "finished"}],
                       summary="old fact", summary_until=2, tokens_in=100, tokens_out=20,
                       step=2, finished=True, stop_reason="done", session_id=sid)
    store.append_step(sid, saved)
    path = store.root / f"{sid}.jsonl"
    original = path.read_bytes()
    state = await resume_task(sid, Config(model="test-model", api_key="unused", base_url="http://127.0.0.1:1"), store=store)
    assert state == saved
    assert path.read_bytes() == original


async def test_legacy_unbound_session_cannot_resume_implicitly(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("task")
    with pytest.raises(ValueError, match="工作区绑定"):
        await resume_task(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)


async def test_cancel_waits_for_an_inflight_disk_write_before_releasing_lock(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class SlowStore(SessionStore):
        def append_step(self, session_id, state):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test disk gate")
            super().append_step(session_id, state)

    store = SlowStore(tmp_path / "sessions")
    running = asyncio.create_task(run_task(
        "task", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), context_token_budget=8001), store=store,
    ))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        sid = store.list_sessions()[0]
        running.cancel()
        await asyncio.sleep(0)
        with pytest.raises(RuntimeError):
            with store.claim(sid):
                pass
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await running
        with store.claim(sid):
            assert store.load(sid).stop_reason == "context_overflow"
    finally:
        release.set()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
