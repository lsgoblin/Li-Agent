"""DeepSeek 流式调用封装。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from openai import NOT_GIVEN, AsyncOpenAI

from .types import StreamEvent, Usage

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"


async def stream_chat(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    max_tokens: int | None = None,
) -> AsyncIterator[StreamEvent]:
    """输出单次响应事件，不读取应用配置。"""
    if max_tokens is not None and (
        type(max_tokens) is not int or max_tokens < 1
    ):
        raise ValueError("max_tokens 必须是正整数。")

    finish_reason: str | None = None
    usage: Usage | None = None
    tool_calls: dict[int, StreamEvent] = {}

    async with AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=60.0,
        max_retries=0,
    ) as client:
        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            stream=True,
            stream_options={"include_usage": True},
            tools=tools or None,
            max_tokens=max_tokens if max_tokens is not None else NOT_GIVEN,
        )

        async with response:
            async for chunk in response:
                if chunk.usage is not None:
                    usage = Usage(
                        prompt_tokens=chunk.usage.prompt_tokens,
                        completion_tokens=chunk.usage.completion_tokens,
                    )

                if not chunk.choices:
                    continue
                if len(chunk.choices) != 1 or chunk.choices[0].index != 0:
                    raise ValueError("只支持单个 assistant choice。")

                choice = chunk.choices[0]
                delta = choice.delta

                for call in delta.tool_calls or []:
                    if type(call.index) is not int or call.index < 0:
                        raise ValueError("工具调用 index 必须是非负整数。")
                    if call.type not in (None, "function"):
                        raise ValueError("只支持 function 工具调用。")

                    if call.index not in tool_calls:
                        tool_calls[call.index] = StreamEvent(
                            kind="tool_call",
                            tool_call_index=call.index,
                        )

                    event = tool_calls[call.index]
                    if call.id:
                        event.tool_call_id += call.id
                    if call.function is not None:
                        if call.function.name:
                            event.tool_name += call.function.name
                        if call.function.arguments:
                            event.tool_args_raw += call.function.arguments

                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    yield StreamEvent(kind="reasoning_delta", text=reasoning)
                if delta.content:
                    yield StreamEvent(kind="text_delta", text=delta.content)

                if choice.finish_reason is not None:
                    finish_reason = choice.finish_reason

    if finish_reason is None:
        raise RuntimeError("响应流结束但缺少结束原因。")

    calls = [tool_calls[index] for index in sorted(tool_calls)]
    if finish_reason == "tool_calls":
        if not calls:
            raise RuntimeError("结束原因为 tool_calls，但没有工具调用。")

        seen_ids: set[str] = set()
        for call in calls:
            if not call.tool_call_id or not call.tool_name:
                raise RuntimeError("工具调用缺少 id 或函数名。")
            if call.tool_call_id in seen_ids:
                raise RuntimeError("多个工具调用使用了相同的 id。")
            seen_ids.add(call.tool_call_id)
    elif calls and finish_reason == "stop":
        raise RuntimeError("工具调用与结束原因 stop 不一致。")

    if usage is not None:
        yield StreamEvent(kind="usage", usage=usage)

    if finish_reason == "tool_calls":
        for call in calls:
            yield call

    yield StreamEvent(kind="done", finish_reason=finish_reason)
