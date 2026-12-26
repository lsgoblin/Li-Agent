"""Read a provider's model metadata without sending conversation data."""

import json

import httpx2 as httpx

from .types import REASONING_EFFORTS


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
