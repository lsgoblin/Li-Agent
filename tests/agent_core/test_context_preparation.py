"""请求准备阶段的停止与异常行为；不构造模型响应。"""

import asyncio
from functools import partial

import pytest

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry


async def test_context_overflow_stops_before_the_first_request():
    def prepare(messages, schemas):
        assert messages == [{"role": "user", "content": "task"}]
        assert schemas == []
        raise OverflowError("input budget exceeded")

    state = await run(
        "task", tools=ToolRegistry(), prepare_messages=prepare,
        stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    )
    assert not state.finished
    assert state.stop_reason == "context_overflow"
    assert state.step == 0
    assert state.tokens_in == state.tokens_out == 0
    assert state.messages == [{"role": "user", "content": "task"}]


@pytest.mark.parametrize("error", [ValueError("invalid context"), asyncio.CancelledError()])
async def test_unexpected_preparation_errors_and_cancellation_propagate(error):
    def prepare(messages, schemas):
        raise error

    with pytest.raises(type(error)):
        await run(
            "task", tools=ToolRegistry(), prepare_messages=prepare,
            stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
        )
