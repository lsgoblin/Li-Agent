"""Stateless Responses API transport for the shared tool loop."""

import json

import httpx2 as httpx

from .native import ProviderError, _frames
from .openai_compatible import chunk_observer
from .types import StreamEvent, Usage, tool_call_error


def response_input(messages, scope=None):
    items, pending = [], set()
    for message in messages:
        role = message["role"]
        content = message.get("content") or ""
        if role == "tool":
            ident = message["tool_call_id"]
            if ident not in pending:
                raise ValueError("工具结果缺少对应调用。")
            pending.remove(ident)
            items.append(dict(type="function_call_output", call_id=ident, output=content))
            continue
        if pending:
            raise ValueError("历史工具调用缺少结果。")
        if isinstance(content, list):
            content = [dict(type="input_image", image_url=p["image_url"]["url"])
                       if p["type"] == "image_url" else dict(type="input_text", text=p["text"])
                       for p in content]
        if content:
            items.append(dict(role=role, content=content))
        for call in message.get("tool_calls", []):
            fn, ident = call["function"], call["id"]
            if not ident or ident in pending or not fn["name"] or not isinstance(json.loads(fn["arguments"]), dict):
                raise ValueError("无效的历史工具调用。")
            pending.add(ident)
            meta = call.get("responses", {})
            if scope and meta.get("scope") == scope:
                for encrypted in meta["reasoning"]:
                    if not isinstance(encrypted, str) or not encrypted:
                        raise ValueError("无效的推理上下文。")
                    items.append(dict(type="reasoning", summary=[], encrypted_content=encrypted))
            items.append(dict(type="function_call", call_id=ident, name=fn["name"], arguments=fn["arguments"]))
    if pending:
        raise ValueError("缺少工具结果。")
    return items


def _usage(raw):
    if not raw:
        return None
    total, output = raw.get("input_tokens"), raw.get("output_tokens")
    if any(type(n) is not int or n < 0 for n in (total, output)):
        return None
    cached = (raw.get("input_tokens_details") or {}).get("cached_tokens")
    return Usage(total, output, cached if type(cached) is int and 0 <= cached <= total else None)


async def _decode(frames, scope):
    # Buffer calls until the terminal response confirms completion. Deltas alone
    # must never trigger side effects on an interrupted stream.
    streamed = False
    completed_calls = []
    async for frame in frames:
        kind = frame["type"]
        if observe := chunk_observer.get():
            observe({"response.output_text.delta": "text", "response.function_call_arguments.delta": "tool",
                     "response.reasoning_summary_text.delta": "reasoning"}.get(kind, "other"), None)
        if kind == "response.output_item.done" and frame["item"]["type"] == "function_call":
            completed_calls.append(frame["item"])
        elif kind in ("response.output_text.delta", "response.refusal.delta"):
            streamed = True
            yield StreamEvent("text_delta", text=frame["delta"])
        elif kind == "response.reasoning_summary_text.delta":
            yield StreamEvent("reasoning_delta", text=frame["delta"])
        elif kind in ("response.failed", "error"):
            raise ProviderError()
        elif kind in ("response.completed", "response.incomplete"):
            response = frame["response"]
            if usage := _usage(response.get("usage")):
                yield StreamEvent("usage", usage=usage)
            if kind == "response.incomplete":
                reason = (response.get("incomplete_details") or {}).get("reason")
                yield StreamEvent("done", finish_reason="length" if reason == "max_output_tokens" else "content_filter")
                return
            if response.get("status", "completed") != "completed" or response.get("error"):
                raise ProviderError()
            calls = []
            output = response.get("output", [])
            if not isinstance(output, list):
                raise ProviderError()
            if completed_calls:
                def identity(item):
                    return item["call_id"], item["name"], item["arguments"]
                if ([identity(item) for item in completed_calls] !=
                        [identity(item) for item in output if item["type"] == "function_call"]):
                    raise ProviderError()
            reasoning = []
            for item in output:
                if item["type"] == "reasoning" and item.get("encrypted_content"):
                    if not isinstance(item["encrypted_content"], str):
                        raise ProviderError()
                    reasoning.append(item["encrypted_content"])
                elif item["type"] == "function_call":
                    if (item.get("status", "completed") != "completed"
                            or not all(isinstance(item[k], str) for k in ("call_id", "name", "arguments"))
                            or not isinstance(json.loads(item["arguments"]), dict)):
                        raise ProviderError()
                    calls.append(StreamEvent("tool_call", tool_call_index=len(calls), tool_name=item["name"],
                                             tool_call_id=item["call_id"], tool_args_raw=item["arguments"]))
                    if scope and reasoning:
                        calls[-1].raw["responses"] = dict(scope=scope, reasoning=reasoning)
                        reasoning = []
                elif item["type"] == "message" and not streamed:
                    for part in item["content"]:
                        if part["type"] in ("output_text", "refusal"):
                            yield StreamEvent("text_delta", text=part.get("text") or part.get("refusal", ""))
            finish = "tool_calls" if calls else "stop"
            if tool_call_error(finish, calls):
                raise ProviderError()
            for call in calls:
                yield call
            yield StreamEvent("done", finish_reason=finish)
            return
    raise ProviderError()


async def stream_responses(messages, tools, *, api_key, base_url, model, max_tokens=None,
                           reasoning_effort=None, scope=None, transport=None):
    body = dict(model=model, input=response_input(messages, scope), stream=True, store=False)
    if tools:
        body["tools"] = [dict(type="function", name=fn["name"], parameters=fn["parameters"],
                              description=fn.get("description", ""), strict=False)
                         for fn in (tool["function"] for tool in tools)]
    if max_tokens is not None:
        body["max_output_tokens"] = max_tokens
    if reasoning_effort is not None:
        body["reasoning"] = {"effort": reasoning_effort}
    try:
        async with httpx.AsyncClient(timeout=60, transport=transport, follow_redirects=False) as client:
            async with client.stream("POST", base_url.rstrip("/") + "/responses",
                                     headers={"Authorization": f"Bearer {api_key}"}, json=body) as response:
                if response.status_code != 200:
                    raise ProviderError(response.status_code)
                async for event in _decode(_frames(response), scope):
                    yield event
    except httpx.TransportError:
        raise ProviderError(503) from None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ProviderError() from None
