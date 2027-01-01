"""RUN-07 的本地调度与落盘验证，模型输入由测试提供。"""

import asyncio
import json
from threading import Barrier, Event

import pytest
from coding_agent.host import lifecycle as harness_runtime

from agent_ai.types import StreamEvent
from agent_core.loop import run
from agent_core.tools import Tool, ToolRegistry, ToolResult
from coding_agent.host import runtime as app
from coding_agent.host.console.status import ChatStatus
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.filesystem import read


def batch_stream(calls, requests=None):
    async def stream(messages, schemas, **kwargs):
        if requests is not None:
            requests.append([message.copy() for message in messages])
        if any(message["role"] == "tool" for message in messages):
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")
            return
        for call_id, name, args in calls:
            yield StreamEvent("tool_call", tool_call_id=call_id, tool_name=name,
                              tool_args_raw=json.dumps(args))
        yield StreamEvent("done", finish_reason="tool_calls")
    return stream


def registry(*tools):
    result = ToolRegistry()
    for tool in tools:
        result.register(tool)
    return result


def probe(name, execute, *, parallel_safe=False, supports_updates=False):
    return Tool(name, name, {"type": "object", "properties": {"value": {}}}, execute,
                parallel_safe=parallel_safe, supports_updates=supports_updates)


def tool_ids(messages):
    return [message["tool_call_id"] for message in messages if message["role"] == "tool"]


def config_for(tmp_path):
    return Config(base_url="http://127.0.0.1:1", model="local-test", api_key="unused",
                  workspace=str(tmp_path), use_summary=False)


async def test_real_reads_overlap_with_completion_events_and_ordered_reopen(tmp_path, monkeypatch):
    (tmp_path / "slow.txt").write_text("first", encoding="utf-8")
    (tmp_path / "fast.txt").write_text("second", encoding="utf-8")
    synced = Barrier(2, timeout=5)
    release_slow = Event()
    read_text = read._read_text
    store = SessionStore(tmp_path / "sessions")
    calls = [("slow", "read", {"path": "slow.txt"}), ("fast", "read", {"path": "fast.txt"})]
    requests, events, toolbar = [], [], []
    config = config_for(tmp_path)
    status = ChatStatus(config)

    def blocked_read(path, *args, **kwargs):
        pending = store.pending(store.list_sessions()[0])
        assert [call["id"] for call in pending["assistant"]["tool_calls"]] == ["slow", "fast"]
        synced.wait()
        if path.name == "slow.txt":
            assert release_slow.wait(5)
        return read_text(path, *args, **kwargs)

    def observe(event):
        events.append(event)
        status.observe(event)
        if event.kind == "tool_end":
            toolbar.append(status.phase)
            if event.data["tool_call_id"] == "fast":
                release_slow.set()

    monkeypatch.setattr(read, "_read_text", blocked_read)
    monkeypatch.setattr(app.requests, "stream_chat", batch_stream(calls, requests))
    state = await asyncio.wait_for(app.run_task("task", config, store=store, on_event=observe), 12)
    assert [(e.kind, e.data["tool_call_id"]) for e in events if e.kind.startswith("tool_")] == [
        ("tool_start", "slow"), ("tool_start", "fast"), ("tool_end", "fast"), ("tool_end", "slow"),
    ]
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert toolbar == ["工具：read", "准备下一请求"]
    assert [m["content"] for m in state.messages if m["role"] == "tool"] == ["1: first", "1: second"]
    assert tool_ids(requests[1]) == tool_ids(state.messages) == ["slow", "fast"]
    reopened = SessionStore(store.root)
    assert reopened.pending(state.session_id) is None
    assert await app.resume_task(state.session_id, config, store=reopened) == state
    assert len(requests) == 2


async def test_serial_fences_keep_conflicting_writes_and_approval_order(tmp_path):
    path = tmp_path / "target.txt"
    path.write_text("initial", encoding="utf-8")
    seen, events = [], []

    async def read_value(value):
        seen.append((value, path.read_text(encoding="utf-8")))
        if value == "broken":
            raise OSError("injected read failure")
        return ToolResult(True, path.read_text(encoding="utf-8"))

    async def write_value(value):
        path.write_text(value, encoding="utf-8")
        seen.append(("write", value))
        return ToolResult(True, value)

    async def update_value(value, *, on_update):
        await on_update(ToolResult(True, value))
        seen.append(("update", value))
        return ToolResult(True, value)

    async def approval():
        seen.append(("approval", path.read_text(encoding="utf-8")))
        return ToolResult(False, "approval", {"requires_approval": True, "approval_contract": 3})

    tools = registry(probe("read", read_value, parallel_safe=True), probe("edit", write_value),
                     probe("streaming", update_value, parallel_safe=True, supports_updates=True),
                     probe("bash", approval))
    calls = [(name, tool, {"value": name}) for name, tool in (
        ("a", "read"), ("broken", "read"), ("one", "edit"), ("two", "edit"),
        ("missing", "unknown"), ("progress", "streaming"), ("b", "read"), ("c", "read"),
    )] + [("ask", "bash", {}), ("skip", "read", {"value": "skip"})]
    result = await run("task", stream=batch_stream(calls), tools=tools, on_event=events.append)
    assert seen[:2] == [("a", "initial"), ("broken", "initial")]
    assert seen[2:5] == [("write", "one"), ("write", "two"), ("update", "progress")]
    assert seen[5:] == [("b", "two"), ("c", "two"), ("approval", "two")]
    assert result.stop_reason == "requires_approval"
    assert tool_ids(result.messages) == [call[0] for call in calls]
    by_id = {m["tool_call_id"]: m for m in result.messages if m["role"] == "tool"}
    assert "injected read failure" in by_id["broken"]["content"]
    assert "未知工具" in by_id["missing"]["content"]
    assert by_id["ask"]["approval_required"] and by_id["ask"]["approval_contract"] == 3
    assert "未执行" in by_id["skip"]["content"]
    order = [(e.kind, e.data["tool_call_id"]) for e in events if e.kind.startswith("tool_")]
    assert order.index(("tool_end", "two")) < order.index(("tool_start", "missing"))
    assert order.index(("tool_end", "missing")) < order.index(("tool_start", "progress"))
    assert order.index(("tool_update", "progress")) < order.index(("tool_start", "b"))


async def test_no_progress_stops_next_parallel_group():
    entered = []
    full = asyncio.Event()
    release = asyncio.Event()

    async def execute():
        entered.append(None)
        if len(entered) == 4:
            full.set()
        await release.wait()
        return ToolResult(True, "same")

    calls = [(f"id-{i}", "read", {}) for i in range(6)]
    running = asyncio.create_task(run("task", stream=batch_stream(calls),
                                      tools=registry(probe("read", execute, parallel_safe=True)),
                                      no_progress_limit=2))
    try:
        await asyncio.wait_for(full.wait(), 3)
        assert len(entered) == 4
        release.set()
        state = await asyncio.wait_for(running, 3)
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    assert state.stop_reason == "no_progress"
    assert len(entered) == len(state.recent_actions) == 4
    assert tool_ids(state.messages) == [call[0] for call in calls]
    assert "未执行" in state.messages[-1]["content"]


@pytest.mark.parametrize("failure", ["cancel", "checkpoint"])
async def test_interrupted_parallel_batch_requires_manual_reopen(tmp_path, monkeypatch, failure):
    store = SessionStore(tmp_path / "sessions")
    config = config_for(tmp_path)
    ready = asyncio.Event()
    cleaned, started, events = [], [], []

    async def execute(value):
        started.append(value)
        try:
            if len(started) == 3:
                ready.set()
            await ready.wait()
            if failure == "cancel" and value != "early":
                await asyncio.Event().wait()
            return ToolResult(True, value)
        finally:
            await asyncio.sleep(0)
            cleaned.append(value)

    ended_early = asyncio.Event()

    def observe(event):
        events.append(event)
        if event.kind == "tool_end" and event.data["tool_call_id"] == "early":
            ended_early.set()

    calls = [(name, "probe", {"value": name}) for name in ("early", "late", "last")]
    tools = registry(probe("probe", execute, parallel_safe=True))
    monkeypatch.setattr(harness_runtime, "build_default_registry", lambda *args, **kwargs: tools)
    monkeypatch.setattr(app.requests, "stream_chat", batch_stream(calls))
    append_step = store.append_step

    def checkpoint(sid, state):
        if tool_ids(state.messages):
            raise OSError("injected checkpoint failure")
        append_step(sid, state)

    if failure == "checkpoint":
        monkeypatch.setattr(store, "append_step", checkpoint)
    running = asyncio.create_task(app.run_task("task", config, store=store, on_event=observe))
    try:
        if failure == "cancel":
            await asyncio.wait_for(ended_early.wait(), 5)
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(running, 5)
            interrupted = [e.data["tool_call_id"] for e in events if e.data.get("interrupted")]
            assert interrupted == ["late", "last"]
            assert events[-1].data["interrupted_tools"]
        else:
            with pytest.raises(OSError, match="checkpoint failure"):
                await asyncio.wait_for(running, 5)
            assert events[-1].data["stop_reason"] == "checkpoint_error:OSError"
            assert events[-1].data["interrupted_tools"]
        assert events[-1].kind == "run_end" and not events[-1].data["persisted"]
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)

    assert sorted(cleaned) == sorted(started) == ["early", "last", "late"]
    reopened = SessionStore(store.root)
    (sid,) = reopened.list_sessions()
    assert tool_ids(reopened.load(sid, allow_pending=True).messages) == []
    assert reopened.pending(sid) is not None
    with pytest.raises(UncertainSessionError):
        await app.resume_task(sid, config, store=reopened)
    assert len(started) == 3


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("values", [(1,), (1, 2, 3)])
async def test_identical_failure_text_distinguishes_calls_and_stops_repeated_batch(parallel, values):
    async def fail(value):
        return ToolResult(False, "denied")

    async def stream(messages, schemas):
        for value in values:
            yield StreamEvent("tool_call", tool_call_id=str(value), tool_name="probe",
                              tool_args_raw=json.dumps({"value": value}))
        yield StreamEvent("done", finish_reason="tool_calls")

    state = await run("task", stream=stream, max_steps=4, no_progress_limit=3,
                      tools=registry(probe("probe", fail, parallel_safe=parallel)))
    assert state.stop_reason == "no_progress" and state.step == 3
    assert len(state.recent_actions) == 3 * len(values)
    assert len(set(state.recent_actions)) == len(values)


async def test_failure_batch_does_not_merge_separate_requests():
    async def fail(value):
        return ToolResult(False, "same message")

    # The same four calls as two identical pairs, but the first pair spans two responses.
    batches = iter([(1,), (2,), (1, 2), ()])

    async def stream(messages, schemas):
        values = next(batches)
        for value in values:
            yield StreamEvent("tool_call", tool_call_id=str(value), tool_name="read",
                              tool_args_raw=json.dumps({"value": value}))
        if not values:
            yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="tool_calls" if values else "stop")

    state = await run("task", stream=stream, tools=registry(probe("read", fail)), no_progress_limit=2)
    assert state.finished and state.step == 4


async def test_failure_signature_includes_tool_name():
    async def fail(value):
        return ToolResult(False, "denied")

    calls = [("1", "first", {"value": 1}), ("2", "second", {"value": 1})]
    state = await run("task", stream=batch_stream(calls), no_progress_limit=2,
                      tools=registry(probe("first", fail), probe("second", fail)))
    assert state.finished and len(set(state.recent_actions)) == 2
