"""Chat Completions 兼容接口真实 API 集成测试：使用环境配置，不替换客户端或响应流。"""

import asyncio
import json

import pytest
from openai import AuthenticationError, PermissionDeniedError

from agent_ai.openai_compatible import stream_chat
from coding_agent.harness.tool_registry import build_default_registry


async def test_live_text_stream_reports_text_usage_and_done(api_config):
    events = []
    response = stream_chat(
        [
            {"role": "system", "content": "This is a connectivity test. Reply briefly."},
            {"role": "user", "content": "Reply with OK."},
        ],
        [],
        api_key=api_config.api_key,
        base_url=api_config.base_url,
        model=api_config.model,
    )
    try:
        async with asyncio.timeout(90):
            async for event in response:
                events.append(event)
    finally:
        await response.aclose()

    text = "".join(event.text for event in events if event.kind == "text_delta")
    assert text.strip(), "真实接口未返回正文。"
    assert all(event.kind != "tool_call" for event in events)

    done = [event for event in events if event.kind == "done"]
    assert len(done) == 1
    assert events[-1] is done[0]
    assert done[0].finish_reason == "stop"

    usage_events = [event for event in events if event.kind == "usage"]
    assert len(usage_events) == 1, "真实接口未返回唯一的请求用量。"
    usage = usage_events[0].usage
    assert usage is not None
    assert usage.prompt_tokens > 0
    assert usage.completion_tokens > 0

    print(
        f"live model={api_config.model}, text_chars={len(text)}, "
        f"prompt_tokens={usage.prompt_tokens}, "
        f"completion_tokens={usage.completion_tokens}, finish_reason=stop"
    )


async def test_live_invalid_key_propagates_authentication_error(api_config):
    events = []
    response = stream_chat(
        [{"role": "user", "content": "Reply with OK."}],
        [],
        api_key="invalid-key-for-integration-test",
        base_url=api_config.base_url,
        model=api_config.model,
    )
    try:
        async with asyncio.timeout(90):
            with pytest.raises((AuthenticationError, PermissionDeniedError)) as rejected:
                async for event in response:
                    events.append(event)
    finally:
        await response.aclose()

    assert rejected.value.status_code in (401, 403)
    assert not events, "鉴权失败不应产生正常响应事件。"


async def test_live_multiple_tool_calls_and_result_ids(api_config, tmp_path):
    expected = {
        "alpha.txt": "ALPHA-731",
        "beta.txt": "BETA-914",
    }
    for name, content in expected.items():
        (tmp_path / name).write_text(content, encoding="utf-8")

    registry = build_default_registry(str(tmp_path))
    tools = [registry.get("read").schema()]
    messages = [
        {
            "role": "system",
            "content": (
                "This is a tool integration test. First issue exactly two read "
                "tool calls in the SAME response, one for alpha.txt and one "
                "for beta.txt. Do not invent file contents. After receiving "
                "both tool results, answer briefly with both filenames and "
                "the exact contents returned by the tools."
            ),
        },
        {"role": "user", "content": "Read alpha.txt and beta.txt now."},
    ]

    async def collect():
        response = stream_chat(
            messages, tools,
            api_key=api_config.api_key,
            base_url=api_config.base_url,
            model=api_config.model,
        )
        try:
            async with asyncio.timeout(90):
                return [event async for event in response]
        finally:
            await response.aclose()

    first = await collect()
    assert first[-1].kind == "done"
    assert first[-1].finish_reason == "tool_calls"
    calls = [event for event in first if event.kind == "tool_call"]
    assert len(calls) == 2, "要求模型在一条响应中返回两个调用。"
    assert all(call.tool_call_id for call in calls)
    assert len({call.tool_call_id for call in calls}) == 2
    indices = [call.tool_call_index for call in calls]
    assert all(type(index) is int and index >= 0 for index in indices)
    assert indices == sorted(indices)
    assert len(set(indices)) == 2
    assert all(call.tool_name == "read" for call in calls)

    arguments = [json.loads(call.tool_args_raw) for call in calls]
    assert all(isinstance(args, dict) for args in arguments)
    assert {args["path"] for args in arguments} == set(expected)

    # 回传模型实际生成的调用及 reasoning；不在测试中伪造模型响应。
    messages.append({
        "role": "assistant",
        "content": "".join(e.text for e in first if e.kind == "text_delta") or None,
        "reasoning_content": "".join(
            e.text for e in first if e.kind == "reasoning_delta"
        ),
        "tool_calls": [
            {
                "id": call.tool_call_id,
                "type": "function",
                "function": {
                    "name": call.tool_name,
                    "arguments": call.tool_args_raw,
                },
            }
            for call in calls
        ],
    })
    for call, args in zip(calls, arguments, strict=True):
        result = await registry.get(call.tool_name).execute(**args)
        assert result.ok, result.content
        assert expected[args["path"]] in result.content
        messages.append({
            "role": "tool",
            "tool_call_id": call.tool_call_id,
            "content": result.to_message(),
        })

    second = await collect()
    assert second[-1].kind == "done"
    assert second[-1].finish_reason == "stop"
    assert all(e.kind != "tool_call" for e in second)
    answer = "".join(e.text for e in second if e.kind == "text_delta")
    assert all(name in answer and content in answer for name, content in expected.items())
    print(f"live tool_calls={len(calls)}, distinct_ids=2, result_roundtrip=passed")


async def test_live_closing_partial_stream_releases_resources(api_config):
    response = stream_chat(
        [{"role": "user", "content": (
            "Write a numbered list from 1 to 1000 in full. Begin immediately. "
            "Do not abbreviate or summarize."
        )}],
        [], api_key=api_config.api_key,
        base_url=api_config.base_url, model=api_config.model,
    )
    try:
        async with asyncio.timeout(90):
            first = await anext(response)
        assert first.kind in ("text_delta", "reasoning_delta")
        # 直接观察生产生成器中的真实 SDK 资源；不提供任何替身响应。
        frame = response.ag_frame
        assert frame is not None
        client = frame.f_locals["client"]
        http_response = frame.f_locals["response"].response
        assert not client.is_closed()
        await response.aclose()
        assert client.is_closed()
        assert http_response.is_closed
        assert [event async for event in response] == []
    finally:
        await response.aclose()


async def test_live_closed_http_response_does_not_emit_done(api_config):
    response = stream_chat(
        [{"role": "user", "content": (
            "Write a numbered list from 1 to 1000 in full. Begin immediately. "
            "Do not abbreviate or summarize."
        )}],
        [], api_key=api_config.api_key,
        base_url=api_config.base_url, model=api_config.model,
    )
    events = []
    try:
        async with asyncio.timeout(90):
            first = await anext(response)
        events.append(first)
        assert first.kind in ("text_delta", "reasoning_delta")
        frame = response.ag_frame
        assert frame is not None
        client = frame.f_locals["client"]
        http_response = frame.f_locals["response"].response

        # 主动关闭已建立的真实 HTTP 响应，不构造或修改服务返回的分片。
        await http_response.aclose()
        with pytest.raises(Exception) as caught:
            async with asyncio.timeout(10):
                async for event in response:
                    events.append(event)
        if isinstance(caught.value, RuntimeError):
            assert "结束原因" in str(caught.value)
        else:
            assert type(caught.value).__name__ in {
                "ReadError", "StreamClosed", "RemoteProtocolError", "APIConnectionError",
            }
        assert all(event.kind != "done" for event in events)
        assert client.is_closed()
        assert http_response.is_closed
    finally:
        await response.aclose()
