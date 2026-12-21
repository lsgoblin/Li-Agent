"""OpenAI Chat Completions 兼容协议的流式适配器。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from contextvars import ContextVar

from openai import DefaultAsyncHttpxClient, NOT_GIVEN, AsyncOpenAI, AsyncStream
from openai.types import CompletionUsage
from openai.types.chat import ChatCompletionChunk

from .types import REASONING_EFFORTS, StreamEvent, Usage


# 仅在消费当前流时安装，观察 SDK 分片，不转发工具参数或正文。
chunk_observer = ContextVar("chunk_observer", default=None)


class _RawCompletionUsage(CompletionUsage):
    # SDK 会把 true、数字字符串和整值浮点归一成 int，保留这两个字段的 JSON 类型。
    prompt_tokens: Any
    completion_tokens: Any


class _ChatCompletionChunk(ChatCompletionChunk):
    usage: _RawCompletionUsage | None = None


def parse_usage(raw: Any) -> Usage | None:
    """原始必需计数无效时用量未知；有效的 prompt 总量已包含缓存。"""
    def count(value):
        return value if type(value) is int and value >= 0 else None

    prompt = count(getattr(raw, "prompt_tokens", None))
    completion = count(getattr(raw, "completion_tokens", None))
    if prompt is None or completion is None:
        return None

    data = raw.model_dump()
    details = data.get("prompt_tokens_details") or {}
    read = count(details.get("cached_tokens"))
    if read is None:
        read = count(data.get("prompt_cache_hit_tokens"))
    write = count(details.get("cache_write_tokens"))
    if read is not None and read > prompt:
        read = None
    if write is not None and (write + (read or 0)) > prompt:
        write = None
    return Usage(prompt, completion, read, write)


async def stream_chat(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    api_key: str,
    base_url: str,
    model: str,
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
) -> AsyncIterator[StreamEvent]:
    """输出单次响应事件，不读取应用配置。"""
    for name, value in (("api_key", api_key), ("base_url", base_url), ("model", model)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} 必须是非空字符串。")
    if max_tokens is not None and (
        type(max_tokens) is not int or max_tokens < 1
    ):
        raise ValueError("max_tokens 必须是正整数。")
    if reasoning_effort is not None and reasoning_effort not in REASONING_EFFORTS:
        raise ValueError("reasoning_effort 不受支持。")

    finish_reason: str | None = None
    usage: Usage | None = None
    tool_calls: dict[int, StreamEvent] = {}

    # Provider-specific round-trip metadata must never reach a different API.
    messages = [dict(m, tool_calls=[{k: v for k, v in c.items() if k != "gemini"}
                                    for c in m["tool_calls"]]) if m.get("tool_calls") else m for m in messages]
    async with (
        AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=0,
                    http_client=DefaultAsyncHttpxClient(follow_redirects=False)) as client,
        client.chat.completions.with_streaming_response.create(
            model=model,
            messages=messages,
            stream=True,
            stream_options={"include_usage": True},
            tools=tools or None,
            max_tokens=max_tokens if max_tokens is not None else NOT_GIVEN,
            extra_body={"reasoning_effort": reasoning_effort} if reasoning_effort is not None else None,
        ) as raw_response,
    ):
        response = await raw_response.parse(to=AsyncStream[_ChatCompletionChunk])
        async with response:
            async for chunk in response:
                if chunk.usage is not None:
                    usage = parse_usage(chunk.usage)
                if observe := chunk_observer.get():
                    delta = chunk.choices[0].delta if chunk.choices else None
                    observe("tool" if delta and delta.tool_calls else
                            "text" if delta and delta.content else
                            "reasoning" if delta and getattr(delta, "reasoning_content", None) else "other", usage)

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
