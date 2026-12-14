"""自动摘要的缓存、增量、费用与失败回退；模型响应使用真实 API。"""

import asyncio
from copy import deepcopy
from functools import partial

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_ai.types import Usage
from agent_core.state import AgentState
from coding_agent.core import context


def history():
    return [
        {"role": "user", "content": "修复 parser.py 并核对测试结果。"},
        {"role": "assistant", "content": (
            "已修改 src/parser.py；测试失败 E_EMPTY_713，尚未修复。" + "x" * 8000
        ), "reasoning_content": "不应进入摘要的推测"},
        {"role": "assistant", "content": "最新进展：" + "y" * 6000},
    ]


async def test_disabled_summary_uses_plain_compaction():
    messages = history()
    policy = context.CompactPolicy(input_token_budget=12000)
    manager = context.SummaryContext(
        policy, partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
        enabled=False,
    )
    assert await manager(messages, []) == context.compact(messages, policy)
    assert manager.summary == ""


async def test_prompt_usage_applies_only_to_the_same_sent_prefix_and_tools():
    messages = history()
    schemas = [{"type": "function", "function": {"name": "read"}}]
    manager = context.SummaryContext(context.CompactPolicy(20000), None, enabled=False)
    manager.system_prompt = "workspace rules"
    prefix = await manager(messages[:2], schemas)
    current = await manager(messages, schemas)
    rough = context.estimate_prompt_tokens(current, tools=schemas)
    delta = rough - context.estimate_prompt_tokens(prefix, tools=schemas)

    manager.observe_request(prefix, schemas, 1000)
    estimate = manager.main_policy.estimate
    assert estimate(prefix, schemas) == 1000
    assert estimate(current, schemas) == 1000 + delta
    changes = [
        (current[:1] + current[2:], schemas),  # 截断、恢复或分支修改
        ([{**current[0], "content": "new rules"}, *current[1:]], schemas),
        (current, [{"type": "function", "function": {"name": "find"}}]),
        (manager._insert(current, "new summary"), schemas),
    ]
    for view, tools in changes:
        assert estimate(view, tools) == context.estimate_prompt_tokens(view, tools=tools)

    for invalid_usage in (None, 0, -1, True):
        manager.observe_request(prefix, schemas, 1000)
        manager.observe_request(current, schemas, invalid_usage)
        assert manager.main_policy.estimate(current, schemas) == rough
    manager.observe_request(prefix, schemas, 1000)
    manager.restore(AgentState(messages=messages, tokens_in=1000))
    assert manager.main_policy.estimate(current, schemas) == rough


async def test_calibrated_budget_equality_and_overflow_use_compaction():
    messages = history()
    policy = context.CompactPolicy(input_token_budget=12000)
    manager = context.SummaryContext(policy, None, enabled=False)
    rough = context.estimate_prompt_tokens(messages)
    delta = rough - context.estimate_prompt_tokens(messages[:2])
    assert rough > policy.input_token_budget
    manager.observe_request(messages[:2], [], policy.input_token_budget - delta)
    assert await manager(messages, []) == messages

    manager.observe_request(messages[:2], [], policy.input_token_budget - delta + 1)
    assert await manager(messages, []) == [messages[0], messages[-1]]


async def test_auto_summary_uses_its_own_budget_after_calibrated_overflow():
    messages = history()
    policy = context.CompactPolicy(input_token_budget=12000)
    summary_attempts = []

    async def incomplete_summary(request, tools):
        assert tools == []
        assert context.estimate_prompt_tokens(request) < policy.input_token_budget
        summary_attempts.append(request)
        for event in ():
            yield event

    manager = context.SummaryContext(policy, incomplete_summary)
    delta = context.estimate_prompt_tokens(messages) - context.estimate_prompt_tokens(messages[:2])
    manager.observe_request(messages[:2], [], policy.input_token_budget - delta)
    assert await manager(messages, []) == messages
    assert not summary_attempts
    manager.observe_request(messages[:2], [], policy.input_token_budget - delta + 1)
    assert await manager(messages, []) == [messages[0], messages[-1]]
    assert len(summary_attempts) == 1 and manager.error == "invalid_response"
    assert manager.trace["summary"] == "response_error"
    assert manager.trace["source"] == "prefix_usage"


async def test_fixed_content_overflow_stops_before_any_summary_request():
    manager = context.SummaryContext(
        context.CompactPolicy(input_token_budget=1),
        partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    )
    with pytest.raises(OverflowError):
        await manager(history(), [])


async def test_summary_reserve_does_not_displace_the_latest_group():
    messages = history()
    policy = context.CompactPolicy(input_token_budget=7000)
    manager = context.SummaryContext(
        policy, partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    )
    assert await manager(messages, []) == context.compact(messages, policy)
    assert manager.error == "summary_no_room"


async def test_oversized_summary_source_falls_back_without_api_request():
    messages = history()
    messages[-1]["content"] = "latest"
    messages[0]["content"] = "task"
    messages[1]["tool_calls"] = [{"id": "a", "function": {"name": "read", "arguments": '{"path":"' + "x" * 40000 + '"}'}}]
    messages.insert(2, {"role": "tool", "tool_call_id": "a", "content": "error"})
    original = deepcopy(messages)
    policy = context.CompactPolicy(input_token_budget=12000)
    manager = context.SummaryContext(
        policy, partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    )
    assert await manager(messages, []) == context.compact(messages, policy)
    assert manager.error == "summary_group_overflow"
    assert await manager(messages, []) == context.compact(messages, policy)
    assert messages == original


def test_summary_usage_flush_does_not_double_count():
    manager = context.SummaryContext(
        context.CompactPolicy(), partial(stream_chat, api_key="unused"),
    )
    manager.summary = "已确认的事实"
    manager.summary_until = 2
    manager.usage = Usage(prompt_tokens=13, completion_tokens=5)
    state = AgentState(tokens_in=100, tokens_out=20)
    manager.flush(state)
    assert (state.tokens_in, state.tokens_out) == (113, 25)
    assert state.summary == manager.summary
    assert state.summary_until == 2
    manager.flush(state)
    assert (state.tokens_in, state.tokens_out) == (113, 25)


async def test_live_summary_cache_and_incremental_source(api_config):
    messages = history()
    original = deepcopy(messages)
    archives = []
    policy = context.CompactPolicy(input_token_budget=12000)

    def stream(request, schemas):
        archives.append(request[1]["content"])
        return stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=4000,
        )

    manager = context.SummaryContext(policy, stream)
    async with asyncio.timeout(120):
        first = await manager(messages, [])
        assert manager.summary and manager.summary_until == 2
        assert manager.trace["summary"] == "applied" and manager.trace["covered_after"] == 2
        assert "E_EMPTY_713" in manager.summary
        assert await manager(messages, []) == first
        assert len(archives) == 1
        assert messages == original
        previous_summary = manager.summary
        messages.append({"role": "assistant", "content": "最新观察：" + "z" * 8000})
        second = await manager(messages, [])
    assert len(archives) == 2
    assert manager.summary_until == 3
    assert previous_summary in archives[1]
    assert "y" * 100 in archives[1]
    assert original[1]["content"] not in archives[1]
    assert second[-1] == messages[-1]
    assert not context.should_compact(second, policy)
    state = AgentState(messages=messages)
    manager.flush(state)
    assert state.tokens_in > 0 and state.tokens_out > 0


async def test_live_failed_summary_is_cached_and_its_usage_is_counted(api_config):
    messages = history()
    calls = []

    def stream(request, schemas):
        calls.append(1)
        return stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=1,
        )

    policy = context.CompactPolicy(input_token_budget=12000)
    manager = context.SummaryContext(policy, stream)
    async with asyncio.timeout(90):
        assert await manager(messages, []) == context.compact(messages, policy)
        assert manager.error == "model_length"
        assert await manager(messages, []) == context.compact(messages, policy)
    assert len(calls) == 1
    state = AgentState(messages=messages)
    manager.flush(state)
    assert state.summary == "" and state.summary_until == 0
    assert state.summary_error == "model_length"
    assert state.tokens_in > 0 and state.tokens_out == 1
