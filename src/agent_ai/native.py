"""Native Messages and streamGenerateContent adapters for the shared tool loop."""
import json
import re
from urllib.parse import quote
from uuid import uuid4

import httpx2 as httpx

from .openai_compatible import chunk_observer
from .types import StreamEvent, Usage


class ProviderError(RuntimeError):
    def __init__(self, status=None):
        status = status if type(status) is int and 300 <= status <= 599 else None
        self.status_code = status
        super().__init__(f"服务商请求失败 HTTP {status}" if status else "服务商响应无效或不完整")


def history(messages, protocol, scope):
    anthropic = protocol == "anthropic"
    system, rows, pending = [], [], {}
    key = "content" if anthropic else "parts"
    for msg in messages:
        role = msg["role"]
        content = msg.get("content") or ""
        if role == "system":
            system.append(content)
            continue
        parts = []
        if role == "tool":
            ident = msg["tool_call_id"]
            if ident not in pending:
                raise ValueError("工具结果缺少匹配调用。")
            name, has_id = pending.pop(ident)
            if anthropic:
                parts.append(dict(type="tool_result", tool_use_id=ident, content=content))
            else:
                result = dict(name=name, response={"result": content})
                if has_id:
                    result["id"] = ident
                parts.append({"functionResponse": result})
            role = "user"
        else:
            if pending:
                raise ValueError("历史工具调用缺少结果。")
            for item in content if isinstance(content, list) else [{"type": "text", "text": content}]:
                if item["type"] == "image_url":
                    mime, data = item["image_url"]["url"].removeprefix("data:").split(";base64,", 1)
                    parts.append(dict(type="image", source=dict(type="base64", media_type=mime, data=data))
                                 if anthropic else {"inlineData": dict(mimeType=mime, data=data)})
                elif item.get("text"):
                    parts.append(dict(type="text", text=item["text"]) if anthropic else {"text": item["text"]})
            for call in msg.get("tool_calls", []):
                ident, fn = call["id"], call["function"]
                args = json.loads(fn["arguments"])
                if anthropic and not re.fullmatch(r"[a-zA-Z0-9_-]+", ident):
                    raise ValueError("工具标识不符合目标协议。")
                if not isinstance(args, dict) or not isinstance(fn["name"], str) or not fn["name"] or ident in pending:
                    raise ValueError("历史工具参数或标识无效。")
                meta = call.get("gemini", {})
                same = meta.get("scope") == scope
                has_id = same and meta.get("has_id")
                pending[ident] = fn["name"], has_id
                if anthropic:
                    parts.append(dict(type="tool_use", id=ident, name=fn["name"], input=args))
                else:
                    fc = dict(name=fn["name"], args=args)
                    if has_id:
                        fc["id"] = ident
                    part = {"functionCall": fc}
                    if same and meta.get("signature"):
                        part["thoughtSignature"] = meta["signature"]
                    elif not same and not any("functionCall" in p for p in parts):
                        # Gemini's documented marker for imported function history.
                        part["thoughtSignature"] = "skip_thought_signature_validator"
                    parts.append(part)
        if not anthropic and role == "assistant":
            role = "model"
        if rows and rows[-1]["role"] == role:
            rows[-1][key].extend(parts)
        elif parts:
            rows.append({"role": role, key: parts})
    if pending:
        raise ValueError("缺少工具结果。")
    return "\n\n".join(system), rows


def request(protocol, messages, tools, model, limit, scope):
    anthropic = protocol == "anthropic"
    system, rows = history(messages, protocol, scope)
    functions = [t["function"] for t in tools]
    if anthropic:
        body = dict(model=model, messages=rows, stream=True, max_tokens=limit or 8192)
        if system:
            body["system"] = system
        if functions:
            body["tools"] = [dict(name=f["name"], description=f.get("description", ""),
                                  input_schema=f["parameters"]) for f in functions]
        return "/messages", body
    body = dict(contents=rows)
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if limit:
        body["generationConfig"] = {"maxOutputTokens": limit}
    if functions:
        body["tools"] = [{"functionDeclarations": [
            dict(name=f["name"], description=f.get("description", ""), parametersJsonSchema=f["parameters"])
            for f in functions]}]
    return f"/models/{quote(model, safe='')}:streamGenerateContent?alt=sse", body


async def _frames(response):
    data = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            yield json.loads("\n".join(data))
            data.clear()
    if data:
        yield json.loads("\n".join(data))


def _usage(data, anthropic):
    def count(field):
        value = data.get(field)
        return value if type(value) is int and value >= 0 else None

    if anthropic:
        prompt, output = count("input_tokens"), count("output_tokens")
        read, write = count("cache_read_input_tokens"), count("cache_creation_input_tokens")
        if prompt is not None and output is not None:
            return Usage(prompt + (read or 0) + (write or 0), output, read, write)
    else:
        prompt, output = count("promptTokenCount"), count("candidatesTokenCount")
        if prompt is not None and output is not None:
            return Usage(prompt, output + (count("thoughtsTokenCount") or 0), count("cachedContentTokenCount"))


def _phase(frame, anthropic):
    if anthropic:
        kind = (frame.get("delta") or frame.get("content_block") or {}).get("type")
        return {"tool_use": "tool", "input_json_delta": "tool", "text_delta": "text"}.get(kind, "other")
    for candidate in frame.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            if "functionCall" in part:
                return "tool"
            if part.get("text"):
                return "reasoning" if part.get("thought") else "text"
    return "other"


async def _decode(frames, anthropic, scope):
    calls, counts, blocks = [], {}, {}
    reason = None
    stopped = False
    async for frame in frames:
        if observe := chunk_observer.get():
            observe(_phase(frame, anthropic), None)
        if "error" in frame:
            error = frame["error"]
            raise ProviderError(error.get("code") or {"overloaded_error": 529, "rate_limit_error": 429,
                "authentication_error": 401, "api_error": 500}.get(error.get("type")))
        if anthropic:
            kind = frame["type"]
            if kind == "message_start":
                counts.update(frame["message"].get("usage", {}))
            elif kind == "content_block_start":
                block = frame["content_block"]
                index = frame["index"]
                if index in blocks:
                    raise ProviderError()
                blocks[index] = block, []
                if block.get("text"):
                    yield StreamEvent("text_delta", text=block["text"])
            elif kind == "content_block_delta":
                block, chunks = blocks[frame["index"]]
                delta = frame["delta"]
                if delta["type"] == "input_json_delta":
                    chunks.append(delta["partial_json"])
                elif delta["type"] == "text_delta":
                    yield StreamEvent("text_delta", text=delta["text"])
            elif kind == "content_block_stop":
                block, chunks = blocks.pop(frame["index"])
                if block["type"] == "tool_use":
                    calls.append(StreamEvent("tool_call", tool_call_id=block["id"], tool_name=block["name"],
                        tool_call_index=len(calls), tool_args_raw="".join(chunks) or json.dumps(block["input"])))
            elif kind == "message_delta":
                counts.update(frame.get("usage", {}))
                reason = {"end_turn": "stop", "stop_sequence": "stop", "tool_use": "tool_calls",
                          "max_tokens": "length", "model_context_window_exceeded": "length",
                          "refusal": "content_filter"}.get(frame["delta"].get("stop_reason"))
            elif kind == "message_stop":
                stopped = True
                break
        else:
            counts.update(frame.get("usageMetadata", {}))
            if frame.get("promptFeedback", {}).get("blockReason"):
                reason = "content_filter"
                break
            for candidate in frame.get("candidates", []):
                if candidate.get("index", 0) != 0 or reason:
                    raise ProviderError()
                for part in candidate.get("content", {}).get("parts", []):
                    if part.get("text"):
                        yield StreamEvent("reasoning_delta" if part.get("thought") else "text_delta", text=part["text"])
                    if "functionCall" in part:
                        fc = part["functionCall"]
                        if "partialArgs" in fc or fc.get("willContinue"):
                            raise ProviderError()
                        calls.append(StreamEvent("tool_call", tool_name=fc["name"], tool_call_index=len(calls),
                            tool_call_id=fc.get("id") or uuid4().hex, tool_args_raw=json.dumps(fc.get("args", {})),
                            raw={"gemini": dict(scope=scope, has_id=bool(fc.get("id")),
                                                signature=part.get("thoughtSignature"))}))
                if finish := candidate.get("finishReason"):
                    reason = ("tool_calls" if calls else "stop") if finish == "STOP" else (
                        "length" if finish == "MAX_TOKENS" else "content_filter" if finish in
                        {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"} else None)
                    if not reason:
                        raise ProviderError()
    if not reason or anthropic and (not stopped or blocks):
        raise ProviderError()
    if reason == "tool_calls":
        if not calls or not all(isinstance(c.tool_name, str) and isinstance(c.tool_call_id, str)
                                and isinstance(json.loads(c.tool_args_raw), dict) for c in calls):
            raise ProviderError()
        for call in calls:
            yield call
    elif reason == "stop" and calls:
        raise ProviderError()
    if usage := _usage(counts, anthropic):
        yield StreamEvent("usage", usage=usage)
    yield StreamEvent("done", finish_reason=reason)


async def stream_native(messages, tools, *, protocol, api_key, base_url, model, max_tokens, scope, transport=None):
    anthropic = protocol == "anthropic"
    headers = ({"x-api-key": api_key, "anthropic-version": "2023-06-01"} if anthropic
               else {"x-goog-api-key": api_key})
    try:
        path, body = request(protocol, messages, tools, model, max_tokens, scope)
        async with httpx.AsyncClient(timeout=60, transport=transport, follow_redirects=False) as client:
            async with client.stream("POST", base_url + path, headers=headers, json=body) as response:
                if response.status_code != 200:
                    raise ProviderError(response.status_code)
                async for event in _decode(_frames(response), anthropic, scope):
                    yield event
    except httpx.TransportError:
        raise ProviderError(503) from None
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ProviderError() from None
