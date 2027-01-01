"""真实模型驱动事件顺序、正文、工具与取消的验收。"""

import asyncio
from dataclasses import replace

import pytest

from coding_agent.host.runtime import run_task
from coding_agent.host.session.store import SessionStore


async def test_live_events_match_messages_and_tool_storage(api_config, tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("version=1\n", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    events = []
    pending_at_start = []
    finished_at_end = []

    def observe(event):
        events.append(event)
        if event.kind == "tool_start":
            pending_at_start.append(store.pending(event.session_id) is not None)
        if event.kind == "message_end":
            # 通知携带副本，订阅者修改数据不会污染真实消息或保存结果。
            event.data["message"]["content"] = "observer mutation"
        if event.kind == "run_end":
            finished_at_end.append(store.load(event.session_id).finished)

    async with asyncio.timeout(120):
        state = await run_task(
            "First say 'Starting the edit.' then use edit to change version=1 to version=2 "
            "in target.txt. After the result, finish with a short confirmation. Use no other tools.",
            replace(api_config, workspace=str(tmp_path), max_steps=5, use_summary=False),
            store=store, on_event=observe,
        )
    assert state.finished and target.read_text(encoding="utf-8") == "version=2\n"
    assert pending_at_start and all(pending_at_start) and finished_at_end == [True]
    assert events[0].kind == "run_start" and events[-1].kind == "run_end"
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert len({e.run_id for e in events}) == 1
    assert all(e.session_id == state.session_id for e in events)
    assert [e.step for e in events if e.kind == "turn_start"] == list(range(1, state.step + 1))
    assert [e.step for e in events if e.kind == "turn_end"] == list(range(1, state.step + 1))
    for event in events:
        if event.kind == "message_end":
            index = event.data["message_index"]
            text = "".join(e.data["text"] for e in events if e.kind == "text_delta"
                           and e.step == event.step)
            assert text == (state.messages[index]["content"] or "")
            assert not text or min(e.sequence for e in events if e.kind == "text_delta"
                                   and e.step == event.step) < event.sequence
    starts = [e for e in events if e.kind == "tool_start"]
    ends = [e for e in events if e.kind == "tool_end"]
    assert starts and len(starts) == len(ends)
    for start, end in zip(starts, ends):
        assert start.data["tool_call_id"] == end.data["tool_call_id"]
        assert start.sequence < end.sequence and end.data["elapsed"] >= 0
        assert end.data["result"].ok
    assert events[-1].data["persisted"] and events[-1].data["stop_reason"] == "done"
    assert events[-1].data["tokens_in"] == state.tokens_in
    assert store.load(state.session_id) == state


async def test_live_cancel_from_text_closes_turn_without_partial_message(api_config, tmp_path):
    store = SessionStore(tmp_path / "sessions")
    events = []

    async def observe(event):
        events.append(event)
        if event.kind == "text_delta":
            asyncio.current_task().cancel()
            await asyncio.sleep(0)

    async with asyncio.timeout(120):
        with pytest.raises(asyncio.CancelledError):
            await run_task("Write a long explanation of Python lists. Do not use tools.",
                           replace(api_config, workspace=str(tmp_path), use_summary=False),
                           store=store, on_event=observe)
    assert any(e.kind == "text_delta" for e in events)
    assert not any(e.kind == "message_end" for e in events)
    assert events[-2].kind == "error" and events[-1].kind == "run_end"
    assert events[-1].data["stop_reason"] == "cancelled"
    assert events[-1].data["persisted"] and not events[-1].data["interrupted_tools"]
    sid = events[-1].session_id
    with store.claim(sid):
        state = store.load(sid)
        assert state.stop_reason == "cancelled" and len(state.messages) == 1


async def test_live_cancel_at_complete_tool_request_does_not_save_unpaired_message(api_config, tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("version=1\n", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    events = []

    async def observe(event):
        events.append(event)
        if event.kind == "message_end" and event.data["message"].get("tool_calls"):
            asyncio.current_task().cancel()
            await asyncio.sleep(0)

    async with asyncio.timeout(120):
        with pytest.raises(asyncio.CancelledError):
            await run_task("Use edit to change version=1 to version=2 in target.txt. Do not read first.",
                           replace(api_config, workspace=str(tmp_path), use_summary=False),
                           store=store, on_event=observe)
    assert any(e.kind == "message_end" and e.data["message"].get("tool_calls") for e in events)
    assert not any(e.kind == "tool_start" for e in events)
    assert target.read_text(encoding="utf-8") == "version=1\n"
    assert events[-1].data["stop_reason"] == "cancelled"
    sid = events[-1].session_id
    assert store.pending(sid) is None
    assert len(store.load(sid).messages) == 1 and store.load(sid).stop_reason == "cancelled"
