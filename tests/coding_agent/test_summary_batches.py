"""完整组分批、持久化、故障注入及真实端点的事实保留。"""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from agent_ai.types import StreamEvent, Usage
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.session.store import SessionStore


def history(size=33_000):
    messages = [{"role": "user", "content": "保留文件路径、当前入口、已通过检查、未验收项目和标识符原文。"}]
    for key, name, args, result in [
        ("write-A", "write", {"path": "src/orbit.py", "content": "start" + "SECRET_BODY" * 8000 + "end"},
         "已创建 src/orbit.py。当前入口为 python -m src.orbit。"),
        ("check-B", "bash", {"command": "pytest -q tests/test_orbit.py"},
         "exit_code=0\n17 passed。未验收项目：浏览器交互 BROWSER_917。"),
    ]:
        messages.extend([
            {"role": "assistant", "content": "x" * size + "\n操作记录", "reasoning_content": "PRIVATE_REASONING",
             "tool_calls": [{"id": key, "type": "function",
                             "function": {"name": name, "arguments": json.dumps(args)}}]},
            {"role": "tool", "tool_call_id": key, "content": result},
        ])
    messages.append({"role": "assistant", "content": "z" * size})
    return messages


async def test_auto_batches_fit_and_keep_pairs():
    messages = history()
    original = deepcopy(messages)
    policy = CompactPolicy(64_000)
    calls = []

    async def stream(request, tools):
        assert tools == [] and policy.estimate(request, tools) <= policy.input_token_budget
        calls.append(request[1]["content"])
        yield StreamEvent("text_delta", text=f"batch-{len(calls)}")
        yield StreamEvent("done", finish_reason="stop")

    manager = SummaryContext(policy, stream)
    boundaries = []

    async def observe():
        boundaries.append(manager.summary_until)

    manager.on_progress = observe
    view = await manager(messages, [])
    assert boundaries == [3, 5]
    assert "write-A" in calls[0] and "已创建 src/orbit.py" in calls[0] and "省略" in calls[0]
    assert "check-B" not in calls[0] and "write-A" not in calls[1]
    assert "batch-1" in calls[1] and "check-B" in calls[1] and "17 passed" in calls[1]
    assert "PRIVATE_REASONING" not in "".join(calls) and "SECRET_BODY" * 100 not in calls[0]
    assert manager.missing_usage == 2 and manager.pending_until == 0
    assert view[-1] == original[-1] and "batch-2" in view[1]["content"]
    assert await manager(messages, []) == view and len(calls) == 2 and messages == original


def saved_history(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    messages = history(9000)
    sid = store.new_session(messages[0]["content"], workspace=tmp_path)
    state = store.load(sid)
    state.messages = messages
    state.step = 3
    state.tokens_in, state.tokens_out = 100, 10
    state.stop_reason = "max_steps"
    store.append_step(sid, state)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", no_skills=True,
                    context_token_budget=24_000, max_output_tokens=4000, context_safety_margin=4000,
                    max_steps=6, use_summary=True, session_dir=str(store.root))
    return store, sid, config


@pytest.mark.parametrize(("failure", "stage"), [
    ("timeout", "stream_error"), ("empty", "response_error"), ("oversize", "candidate_overflow"),
    ("cancel", "cancelled"), ("local", "local_overflow"),
])
async def test_second_batch_restart_preserves_coverage_and_usage(tmp_path, monkeypatch, failure, stage):
    store, sid, config = saved_history(tmp_path)
    original = store.load(sid)
    calls = []
    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.retry_delay", lambda exc, attempt: 0)
    monkeypatch.setattr(ToolRegistry, "get", lambda *args: pytest.fail("history tool replayed"))
    if failure == "local":
        # 同一组在原窗口内无法容纳目标路径，扩大窗口后从失败位置继续。
        original.messages[3]["tool_calls"][0]["function"]["arguments"] = json.dumps({"cwd": "p" * 17000})
        sid = store.new_session(original.messages[0]["content"], workspace=tmp_path)
        original.session_id = sid
        store.append_step(sid, original)

    async def stream(messages, schemas, **kwargs):
        assert not schemas
        calls.append(messages[1]["content"])
        if len(calls) == 1:
            yield StreamEvent("text_delta", text="FIRST")
            yield StreamEvent("usage", usage=Usage(11, 2))
        else:
            saved = SessionStore(store.root).load(sid)
            assert saved.summary == "FIRST" and saved.summary_until == 3 and saved.summary_pending_until == 5
            assert "write-A" not in calls[-1] and "FIRST" in calls[-1] and "check-B" in calls[-1]
            if failure == "timeout":
                raise TimeoutError
            if failure == "oversize":
                yield StreamEvent("text_delta", text="x" * 20_000)
            yield StreamEvent("usage", usage=Usage(7, 1))
            if failure == "cancel":
                raise asyncio.CancelledError
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    attempt = app.compact_session(sid, config, store=store)
    if failure in ("cancel", "local"):
        with pytest.raises(asyncio.CancelledError if failure == "cancel" else app.CompactSummaryBudgetError):
            await attempt
    else:
        await attempt
    store = SessionStore(store.root)
    paused = store.load(sid)
    assert paused.summary_until == 3 and paused.summary == "FIRST"
    assert paused.summary_stage == stage and paused.summary_pending_until == paused.summary_attempted_until == 5
    assert paused.messages == original.messages
    assert len(calls) == {"timeout": 3, "local": 1}.get(failure, 2)
    assert paused.summary_missing_usage == (2 if failure == "timeout" else 0)
    assert len(store.metrics(sid)) == len(calls)

    async def resume(messages, schemas, **kwargs):
        text = messages[1]["content"]
        assert "FIRST" in text and "write-A" not in text and "check-B" in text
        yield StreamEvent("text_delta", text="SECOND")
        yield StreamEvent("usage", usage=Usage(13, 3))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", resume)
    done = await app.compact_session(sid, replace(config, context_token_budget=60_000), store=store)
    assert done.summary_until == 5 and done.summary == "SECOND"
    assert not done.summary_error and not done.summary_stage and not done.summary_pending_until
    assert done.messages == original.messages and done.step == original.step
    rows = store.metrics(sid)
    assert len(rows) == len(calls) + 1 and all(r["purpose"] == "summary" for r in rows)
    assert done.tokens_in == 100 + sum(r["usage"]["prompt_tokens"] for r in rows if r["usage"])
    assert done.tokens_out == 10 + sum(r["usage"]["completion_tokens"] for r in rows if r["usage"])
    assert store.load(sid) == done


async def test_live_two_batches_keep_facts(api_config):
    policy = CompactPolicy(64_000)
    requests = []
    boundaries = []
    raw = app.requests.configured_stream(replace(api_config, max_output_tokens=2000))

    def stream(messages, schemas):
        assert len(requests) < 2 and policy.estimate(messages, schemas) <= 64_000
        requests.append(messages)
        return raw(messages, schemas)

    manager = SummaryContext(policy, stream)

    async def observe():
        boundaries.append(manager.summary_until)

    manager.on_progress = observe
    async with asyncio.timeout(120):
        await manager(history(), [])
    assert boundaries == [3, 5] and not manager.error
    assert "src/orbit.py" in manager.summary and "python -m src.orbit" in manager.summary
    assert "pytest" in manager.summary and "17" in manager.summary and "BROWSER_917" in manager.summary
    assert any(word in manager.summary for word in ("未验收", "待验收", "未验证", "尚未"))
    assert manager.usage.prompt_tokens > 0 and not manager.missing_usage


async def test_auto_partial_failure_reloads_under_larger_budget(tmp_path, monkeypatch):
    store, sid, config = saved_history(tmp_path)
    initial = store.load(sid)
    initial.messages[-1]["content"] = "latest"
    sid = store.new_session(initial.messages[0]["content"], workspace=tmp_path)
    initial.session_id = sid
    store.append_step(sid, initial)
    original = deepcopy(initial.messages)
    monkeypatch.setattr(ToolRegistry, "get", lambda *args: pytest.fail("history tool replayed"))
    batches = []
    mains = []

    async def stream(messages, schemas, **kwargs):
        if schemas:
            mains.append(messages)
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("usage", usage=Usage(8, 2))
            yield StreamEvent("done", finish_reason="stop")
            return
        batches.append(messages[1]["content"])
        if len(batches) == 2:
            saved = SessionStore(store.root).load(sid)
            assert saved.summary_until == 3 and saved.tokens_in == 111
            assert saved.summary_stage == "pending"
            yield StreamEvent("usage", usage=Usage(3, 1))
            raise asyncio.CancelledError
        yield StreamEvent("text_delta", text="FIRST" if len(batches) == 1 else "SECOND")
        yield StreamEvent("usage", usage=Usage(11, 2))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with pytest.raises(asyncio.CancelledError):
        await app.resume_task(sid, config, store=store)
    paused = store.load(sid)
    assert not mains and paused.tokens_in == 114 and paused.summary_stage == "cancelled"
    assert paused.summary_until == 3 and paused.summary_pending_until == 5
    assert paused.messages == original and paused.stop_reason == "cancelled"
    done = await app.resume_task(sid, replace(config, context_token_budget=200_000), store=SessionStore(store.root))
    assert done.finished and done.summary_until == 5 and not done.summary_pending_until
    assert len(mains) == 1 and len(batches) == 3 and batches[1] == batches[2]
    assert "FIRST" in batches[2] and "write-A" not in batches[2]
    assert done.messages[:-1] == original and store.load(sid) == done
    assert (done.tokens_in, done.tokens_out) == (133, 17)
    assert [m["role"] for m in mains[0]] == ["system", "user", "user", "assistant"]
    assert "SECOND" in mains[0][2]["content"]


@pytest.mark.parametrize(("failed_batch", "covered"), [(1, 0), (2, 3)])
async def test_auto_summary_resumes_in_same_run(failed_batch, covered):
    messages = history(17_000)
    original = deepcopy(messages)
    policy = CompactPolicy(32_000)
    attempts = []

    async def stream(request, tools):
        attempts.append(request[1]["content"])
        assert not tools and policy.estimate(request, tools) <= policy.input_token_budget
        if len(attempts) != failed_batch:
            yield StreamEvent("text_delta", text=f"summary-{len(attempts)}")
        yield StreamEvent("usage", usage=Usage(11, 2))
        yield StreamEvent("done", finish_reason="stop")

    manager = SummaryContext(policy, stream)
    first = await manager(messages, [])
    assert manager.summary_until == covered and manager.pending_until == 5
    assert first[-1] == messages[-1] and policy.estimate(first, []) <= 32_000
    assert manager.trace["summary"] == "response_error"
    state = AgentState(messages=messages)
    manager.flush(state)
    assert state.summary_attempted_until == (3 if failed_batch == 1 else 5)

    # 一次工具调用与其结果是一组，重复准备相同历史不应消耗退避间隔。
    messages.extend([
        {"role": "assistant", "content": "next", "tool_calls": [
            {"id": "new", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "new", "content": "ok"},
    ])
    for _ in range(3):
        view = await manager(messages, [])
        assert manager.trace["summary"] == "already_attempted" and len(attempts) == failed_batch
        assert manager.summary_until == covered and manager.pending_until == 5
        assert policy.estimate(view, []) <= 32_000 and view[-2:] == messages[-2:]
        if covered:
            assert "summary-1" in first[1]["content"] and "summary-1" in view[1]["content"]

    messages.append({"role": "assistant", "content": "y" * 17_000})
    view = await manager(messages, [])
    assert manager.trace["summary"] == "applied"
    assert manager.trace["covered_before"] == covered and manager.summary_until == 6
    assert not manager.pending_until and not manager.stage and not manager.error
    assert attempts[failed_batch] == attempts[failed_batch - 1]
    assert len(attempts) == 4 and "summary-4" in view[1]["content"]
    assert policy.estimate(view, []) <= 32_000 and view[-3:] == messages[-3:]
    assert messages[:len(original)] == original
    manager.flush(state)
    manager.flush(state)
    assert (state.tokens_in, state.tokens_out) == (44, 8)


async def test_auto_summary_backoff_with_unchanged_target():
    messages = [{"role": "user", "content": "task"},
                {"role": "assistant", "content": "x" * 17_000},
                {"role": "assistant", "content": "y" * 17_000}]
    attempts = []

    async def stream(request, tools):
        attempts.append(step)
        if step == 190:
            yield StreamEvent("text_delta", text="recovered")
        yield StreamEvent("done", finish_reason="stop")

    manager = SummaryContext(CompactPolicy(32_000), stream)
    for step in range(191):
        if step:
            messages.append({"role": "assistant", "content": str(step)})
        await manager(messages, [])
        assert manager.trace["target"] == 2
    assert attempts == [0, 2, 6, 14, 30, 62, 126, 190]
    assert manager.summary_until == 2 and manager.missing_usage == len(attempts)

    # 新一轮失败从最短间隔开始，恢复快照则立即接续待处理组。
    for step in range(191, 194):
        messages.append({"role": "assistant", "content": "z" * 17_000 if step == 191 else str(step)})
        await manager(messages, [])
    assert attempts[-2:] == [191, 193]
    state = AgentState(messages=messages)
    manager.flush(state)
    manager.restore(state)
    await manager(messages, [])
    assert attempts[-2:] == [193, 193]


async def test_single_large_group_keeps_middle_evidence_and_prior_summary_on_failure():
    messages = history()
    messages[2]["content"] = "a" * 9000 + "失败 E_MIDDLE_58" + "b" * 9000
    messages[1]["content"] = "x" * 80000 + "待办 TODO_239" + "y" * 7000
    messages = [messages[0], {"role": "assistant", "content": "covered"}, *messages[1:3], messages[-1]]
    seen = []

    async def stream(request, tools):
        seen.append(request[1]["content"])
        yield StreamEvent("done", finish_reason="stop")

    manager = SummaryContext(CompactPolicy(64_000), stream)
    manager.summary_until = 2
    manager.summary = "prior-summary"
    view = await manager(messages, [])
    assert len(seen) == 1 and "E_MIDDLE_58" in seen[0] and "TODO_239" in seen[0]
    assert "prior-summary" in view[1]["content"] and view[-1] == messages[-1]
    assert manager.summary_until == 2 and manager.pending_until == 4


def test_reject_partial_group_boundaries_and_load_legacy_snapshot(tmp_path):
    store, sid, _ = saved_history(tmp_path)
    state = store.load(sid)
    old = {k: v for k, v in vars(state).items() if k not in {
        "summary_attempted_until", "summary_pending_until", "summary_stage", "summary_missing_usage",
    }}
    assert store._state(old, state.messages[0]["content"], sid) == state
    for attempt, target in [(2, 5), (3, 4), (5, 3), (3, 6)]:
        invalid = replace(state, summary_attempted_until=attempt, summary_pending_until=target,
                          summary_stage="stream_error")
        with pytest.raises(ValueError, match="待处理边界"):
            store.append_step(sid, invalid)
    assert store.load(sid) == state
