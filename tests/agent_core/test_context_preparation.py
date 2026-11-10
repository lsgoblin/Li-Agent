"""请求准备阶段的停止与异常行为；不构造模型响应。"""

import asyncio
from contextlib import suppress
from functools import partial

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry


@pytest.mark.parametrize("mode", ["sync", "async", "wrapped"])
async def test_context_overflow_stops_before_the_first_request(mode):
    def prepare_sync(messages, schemas):
        assert messages == [{"role": "user", "content": "task"}]
        assert schemas == []
        raise OverflowError("input budget exceeded")

    async def prepare_async(messages, schemas):
        await asyncio.sleep(0)
        return prepare_sync(messages, schemas)

    prepare = (
        prepare_sync if mode == "sync" else prepare_async if mode == "async"
        else lambda messages, schemas: prepare_async(messages, schemas)
    )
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
@pytest.mark.parametrize("mode", ["sync", "async", "wrapped"])
async def test_unexpected_preparation_errors_and_cancellation_propagate(error, mode):
    def prepare_sync(messages, schemas):
        raise error

    async def prepare_async(messages, schemas):
        await asyncio.sleep(0)
        return prepare_sync(messages, schemas)

    prepare = (
        prepare_sync if mode == "sync" else prepare_async if mode == "async"
        else lambda messages, schemas: prepare_async(messages, schemas)
    )
    with pytest.raises(type(error)):
        await run(
            "task", tools=ToolRegistry(), prepare_messages=prepare,
            stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
        )


async def test_cancelling_a_suspended_preparation_runs_its_cleanup():
    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def prepare(messages, schemas):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    running = asyncio.create_task(run(
        "task", tools=ToolRegistry(), prepare_messages=prepare,
        stream=partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1"),
    ))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        assert cleaned.is_set()
    finally:
        running.cancel()
        with suppress(asyncio.CancelledError):
            await running
