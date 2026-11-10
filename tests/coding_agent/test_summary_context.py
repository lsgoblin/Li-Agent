"""自动摘要的缓存、增量、费用与失败回退；模型响应使用真实 API。"""

import asyncio
from copy import deepcopy
from functools import partial
import json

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
    messages[1]["content"] = "x" * 40000
    original = deepcopy(messages)
    policy = context.CompactPolicy(input_token_budget=12000)
    manager = context.SummaryContext(
        policy, partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    )
    assert await manager(messages, []) == context.compact(messages, policy)
    assert manager.error == "summary_error:OverflowError"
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
        archives.append(json.loads(request[1]["content"]))
        return stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=4000,
        )

    manager = context.SummaryContext(policy, stream)
    async with asyncio.timeout(120):
        first = await manager(messages, [])
        assert manager.summary and manager.summary_until == 2
        assert "E_EMPTY_713" in manager.summary
        assert await manager(messages, []) == first
        assert len(archives) == 1
        assert messages == original
        previous_summary = manager.summary
        messages.append({"role": "assistant", "content": "最新观察：" + "z" * 8000})
        second = await manager(messages, [])
    assert len(archives) == 2
    assert manager.summary_until == 3
    assert any(previous_summary in m.get("content", "") for m in archives[1])
    assert any("y" * 100 in m.get("content", "") for m in archives[1])
    assert all(m.get("content") != original[1]["content"] for m in archives[1])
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
