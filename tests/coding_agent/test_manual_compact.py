import asyncio
from dataclasses import replace

import pytest

from agent_ai.types import Usage
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.summary.strategy import SummaryResult, SummaryContext
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.host.session.store import SessionStore


def session(store, workspace):
    sid = store.new_session("修复功能", workspace=workspace)
    state = store.load(sid)
    for turn in range(2):
        if turn:
            state = state.next_turn("继续完善")
            store.append_step(sid, state)
        state.messages.append({"role": "assistant", "content": "完成" * 500})
        state.step += 1
        state.finished = True
        state.stop_reason = "done"
        store.append_step(sid, state)
    return sid


async def test_manual_compaction_saves_only_summary_and_reported_usage(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    before = store.load(sid)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(store.root), use_summary=False)

    async def summarize(messages, policy, *, stream, focus, **kwargs):
        assert focus == "保留接口名称"
        assert messages[0] == before.messages[0]
        return SummaryResult(text="已修复功能，正在完善。", usage=Usage(prompt_tokens=10, completion_tokens=3))

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize)
    result = await app.compact_session(sid, config, focus="保留接口名称", store=store)
    assert result.messages == before.messages
    assert result.step == before.step and result.stop_reason == before.stop_reason
    assert result.summary_until == 3
    assert result.tokens_in == before.tokens_in + 10
    assert result.tokens_out == before.tokens_out + 3
    assert store.load(sid) == result

    context = SummaryContext(CompactPolicy(), None, enabled=False)
    context.restore(result)
    view = await context(result.messages, [])
    assert result.summary in view[1]["content"]
    assert len(view) < len(result.messages) + 1
    with pytest.raises(ValueError, match="没有新增"):
        await app.compact_session(sid, config, store=store)


async def test_failed_summary_keeps_previous_history_and_usage(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    before = store.load(sid)

    async def summarize(*args, **kwargs):
        return SummaryResult(error="model_length", usage=Usage(prompt_tokens=10, completion_tokens=3))

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize)
    result = await app.compact_session(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert result.summary == before.summary
    assert result.summary_until == before.summary_until
    assert result.messages == before.messages
    assert result.summary_error == "model_length"
    assert result.tokens_in == 10 and result.tokens_out == 3


async def test_cancelled_compaction_keeps_saved_state_and_unlocks(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    before = store.load(sid)
    started = asyncio.Event()

    async def summarize(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize)
    task = asyncio.create_task(app.compact_session(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with store.claim(sid):
        saved = store.load(sid)
        assert saved.messages == before.messages and saved.summary_until == 0
        assert saved.summary_stage == "cancelled" and saved.summary_pending_until == 3


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress"])
async def test_compaction_refuses_protected_stop_reasons(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    with pytest.raises(ValueError, match="禁止压缩"):
        await app.compact_session(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)


async def test_live_manual_summary_can_continue_with_saved_context(api_config, tmp_path):
    store = SessionStore(api_config.session_dir)
    sid = session(store, tmp_path)
    config = replace(api_config, workspace=str(tmp_path), use_summary=False, max_steps=3)
    before = store.load(sid)
    async with asyncio.timeout(90):
        result = await app.compact_session(sid, config, focus="保留当前任务与进展", store=store)
        assert not result.summary_error, result.summary_error
        assert result.summary and result.messages == before.messages
        continued = await app.submit_turn(sid, "不要调用工具，简要说明之前的任务是什么。", config, store=store)
    assert continued.finished
    assert continued.messages[:len(result.messages)] == result.messages
