"""摘要边界与真实模型验收；静态存档仅作为输入，不构造模型响应。"""

import asyncio
from copy import deepcopy
from functools import partial
import json

import pytest

from agent_ai.openai_compatible import stream_chat
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary import strategy as context


def archive():
    return [
        {"role": "user", "content": "修复 src/parser.py，然后验证空输入。"},
        {
            "role": "assistant", "content": "准备修改后运行测试。",
            "reasoning_content": "PRIVATE-REASONING-391: 也许测试已经通过，但这不是证据。",
            "tool_calls": [{"id": "edit_1", "type": "function", "function": {
                "name": "edit", "arguments": '{"path":"src/parser.py"}',
            }}],
        },
        {"role": "tool", "tool_call_id": "edit_1", "content": (
            "工具执行成功：src/parser.py 已新增空输入检查。"
        )},
        {
            "role": "assistant", "content": None,
            "reasoning_content": "PRIVATE-REASONING-391: 需要读取实际测试结果。",
            "tool_calls": [{"id": "bash_1", "type": "function", "function": {
                "name": "bash", "arguments": '{"command":"pytest -q"}',
            }}],
        },
        {"role": "tool", "tool_call_id": "bash_1", "content": (
            "工具执行失败：FAILED tests/test_parser.py::test_empty，错误 E_EMPTY_713。"
            "尚未修复此失败，也没有后续测试结果。"
        )},
    ]


@pytest.mark.parametrize("messages", [
    [],
    [{"role": "tool", "tool_call_id": "orphan", "content": "x"}],
    archive()[:-1],
])
async def test_summary_rejects_empty_or_unpaired_archive_before_request(messages):
    original = deepcopy(messages)
    with pytest.raises(ValueError):
        await context.summarize(
            messages, CompactPolicy(),
            stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
        )
    assert messages == original


async def test_summary_rejects_oversized_request_before_model_call():
    messages = archive()
    original = deepcopy(messages)
    with pytest.raises(OverflowError):
        await context.summarize(
            messages, CompactPolicy(input_token_budget=1),
            stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
        )
    assert messages == original


async def test_live_summary_keeps_evidence_and_reports_usage(api_config):
    messages = archive()
    original = deepcopy(messages)
    requests = []

    def stream(request, schemas):
        assert schemas == []
        assert [message["role"] for message in request] == ["system", "user"]
        source = json.loads(request[1]["content"])
        assert source == [
            {key: value for key, value in message.items() if key != "reasoning_content"}
            for message in original
        ]
        assert "PRIVATE-REASONING-391" not in request[1]["content"]
        requests.append(deepcopy(request))
        return stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=4000,
        )

    async with asyncio.timeout(90):
        result = await context.summarize(messages, CompactPolicy(), stream=stream)
    assert not result.error, result.error
    assert result.text.strip()
    assert "src/parser.py" in result.text
    assert "E_EMPTY_713" in result.text
    assert "PRIVATE-REASONING-391" not in result.text
    assert result.usage is not None
    assert result.usage.prompt_tokens > 0
    assert 0 < result.usage.completion_tokens <= 4000
    assert len(requests) == 1
    assert messages == original


async def test_live_truncated_summary_is_unusable_but_keeps_usage(api_config):
    def stream(request, schemas):
        return stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=1,
        )

    async with asyncio.timeout(90):
        result = await context.summarize(archive(), CompactPolicy(), stream=stream)
    assert result.error == "model_length"
    assert result.text == ""
    assert result.usage is not None
    assert result.usage.prompt_tokens > 0
    assert 0 < result.usage.completion_tokens <= 1


async def test_live_summary_cancellation_propagates_and_closes_the_model(api_config):
    started = asyncio.Event()
    resources = {}

    async def stream(request, schemas):
        response = stream_chat(
            request, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model, max_tokens=4000,
        )
        try:
            async for event in response:
                if not resources:
                    frame = response.ag_frame
                    assert frame is not None
                    resources["client"] = frame.f_locals["client"]
                    resources["response"] = frame.f_locals["response"]
                yield event
                started.set()
                await asyncio.Event().wait()
        finally:
            await response.aclose()

    running = asyncio.create_task(context.summarize(
        archive(), CompactPolicy(), stream=stream,
    ))
    waiting = asyncio.create_task(started.wait())
    try:
        async with asyncio.timeout(90):
            await asyncio.wait({running, waiting}, return_when=asyncio.FIRST_COMPLETED)
            if running.done():
                await running
                pytest.fail("真实摘要流提前结束，未进入取消验收窗口。")
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        assert resources["client"].is_closed()
        assert resources["response"].response.is_closed
    finally:
        running.cancel()
        waiting.cancel()
        await asyncio.gather(running, waiting, return_exceptions=True)
