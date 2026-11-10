"""输出上限的本地校验及真实 API 验证，不构造模型响应。"""

import asyncio

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "16"])
async def test_invalid_max_tokens_is_rejected_before_request(limit):
    response = None
    with pytest.raises(ValueError, match="max_tokens"):
        try:
            response = stream_chat(
                [{"role": "user", "content": "task"}], [],
                api_key="unused", base_url="http://127.0.0.1:1", model="test-model", max_tokens=limit,
            )
            await anext(response)
        finally:
            if response is not None:
                await response.aclose()


async def test_live_output_cap_reports_model_length(api_config):
    def stream(messages, schemas):
        return stream_chat(
            messages, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=16,
        )

    async with asyncio.timeout(90):
        state = await run(
            "Write a detailed explanation of binary search in at least 500 words. "
            "Include its proof of correctness and several examples.",
            stream=stream, tools=ToolRegistry(), max_steps=1,
        )
    assert not state.finished
    assert state.stop_reason == "model_length"
    assert state.step == 1
    assert state.tokens_in > 0
    assert 0 < state.tokens_out <= 16
    assert [message["role"] for message in state.messages] == ["user"]
