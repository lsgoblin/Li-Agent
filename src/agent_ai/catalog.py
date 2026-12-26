"""Read a provider's model metadata without sending conversation data."""

import json
import re

import httpx2 as httpx

from .types import REASONING_EFFORTS


_FIELD = re.compile(r"reasoning[._ ]effort|推理强度|li_agent_probe", re.I)
_LIST = re.compile(
    r"\b(?:supported|allowed|valid|permitted|accepted)\s+(?:reasoning[._ ]efforts?\s+)?(?:values|options|levels|efforts)"
    r"|\bone of\b|input should be|允许的值|可选值|支持的(?:取值|值|档位)", re.I)


def _allowed_efforts(payload):
    """Only trust explicit effort enums. Never surface the server's error text."""
    if not isinstance(payload, dict):
        return None
    errors = payload.get("error", payload.get("detail", payload))
    for error in errors if isinstance(errors, list) else [errors]:
        if isinstance(error, str):
            error = {"message": error}
        if not isinstance(error, dict):
            continue
        field = error.get("param") or error.get("loc") or error.get("field")
        if isinstance(field, list):
            field = ".".join(map(str, field))
        message = error.get("message") or error.get("msg") or ""
        if not isinstance(message, str) or not _FIELD.search(str(field or message)):
            continue
        values = error.get("allowed_values") or error.get("supported_values") or error.get("allowed")
        if not isinstance(values, list):
            marker = _LIST.search(message)
            if not marker:
                continue
            tail = message[marker.end():].strip()
            tail = re.sub(r"^(?:are|is)\b", "", tail, flags=re.I).lstrip(" \n\t:：=[(")
            tail = re.split(r"[\]).;。\n]", tail, maxsplit=1)[0]
            values = re.findall(r"[a-zA-Z0-9_-]+", tail.lower())
            if any(v not in (*REASONING_EFFORTS, "and", "or") for v in values):
                continue
        levels = tuple(v for v in REASONING_EFFORTS if v in values)
        if levels:
            return levels
    return None


async def probe_efforts(protocol, url, key, model):
    """One explicit validation request, with no history, tools or retries."""
    if protocol == "responses":
        path = "/responses"
        body = dict(model=model, input=".", store=False, max_output_tokens=16,
                    reasoning={"effort": "li_agent_probe"})
    elif protocol == "openai":
        path = "/chat/completions"
        body = dict(model=model, messages=[{"role": "user", "content": "."}],
                    max_tokens=1, reasoning_effort="li_agent_probe")
    else:
        raise ValueError("当前协议不支持刷新推理档位。")
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            async with client.stream("POST", url.rstrip("/") + path, json=body,
                                     headers={"Authorization": f"Bearer {key}"}) as reply:
                if reply.status_code not in (400, 422):
                    if reply.status_code == 200:
                        raise ValueError("端点接受了探测请求，无法确认档位，可能产生用量。")
                    raise ValueError(f"刷新推理档位失败（HTTP {reply.status_code}）。")
                data = bytearray()
                async for chunk in reply.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 65536:
                        raise ValueError("档位响应过大。")
                levels = _allowed_efforts(json.loads(data))
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("刷新失败，网络或端点响应异常。") from None
    if not levels:
        raise ValueError("端点没有明确列出可识别的推理档位。")
    return levels


async def list_models(protocol, url, key, *, transport=None):
    gemini = protocol == "gemini"
    anthropic = protocol == "anthropic"
    if gemini:
        headers = {"x-goog-api-key": key}
    elif anthropic:
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        headers = {"Authorization": f"Bearer {key}"}
    models, params = {}, {}
    async with httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=3) as client:
        for _ in range(10):
            async with client.stream("GET", url.rstrip("/") + "/models", headers=headers, params=params) as reply:
                reply.raise_for_status()
                data = bytearray()
                async for chunk in reply.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 2_000_000:
                        raise ValueError("目录过大")
            page = json.loads(data)
            rows = page.get("models" if gemini else "data")
            if not isinstance(rows, list):
                raise ValueError("模型目录格式无效")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = row.get("name" if gemini else "id")
                if not isinstance(name, str) or (len(key) >= 4 and key in name) or name.startswith("sk-"):
                    continue
                if gemini:
                    if "generateContent" not in row.get("supportedGenerationMethods", ["generateContent"]):
                        continue
                    name = name.removeprefix("models/")
                if (not name or name in (".", "..") or len(name) > 254 or not name.isprintable()
                        or any(c.isspace() or c in "'\"\\" for c in name)):
                    continue
                levels = row.get("supported_reasoning_efforts", row.get("reasoning_efforts", row.get("reasoningEfforts")))
                models[name] = (tuple(x for x in REASONING_EFFORTS if x in levels)
                                if isinstance(levels, list) and not (gemini or anthropic) else None)
                if len(models) > 4096:
                    raise ValueError("目录过大")
            if gemini and page.get("nextPageToken"):
                params = {"pageToken": page["nextPageToken"]}
            elif anthropic and page.get("has_more"):
                params = {"after_id": page["last_id"]}
            else:
                return models
        raise ValueError("目录页数过多")
