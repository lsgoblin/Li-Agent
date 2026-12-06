"""实际请求指标；与完整 Agent 快照计数分开，不回灌累计 token。"""

import asyncio
from dataclasses import asdict, replace
from time import monotonic

from ..config import Config
from .disk import run_disk
from .export import redact


async def measured_stream(stream, messages, schemas, *, store, session_id, config, purpose):
    started = monotonic()
    usage = None
    outcome = "incomplete"
    response = stream(messages, schemas)
    try:
        async for event in response:
            if event.kind == "usage":
                usage = event.usage
            if event.kind == "done" and event.finish_reason:
                outcome = event.finish_reason
                # 保留协议固定值，只有端点提供的额外文本需要脱敏。
                if outcome not in ("stop", "tool_calls", "length", "content_filter", "function_call"):
                    secrets = (config.api_key, config.api_key.strip(), *Config.export_secrets_from_env())
                    outcome = redact(outcome, secrets)
                    if outcome != event.finish_reason:
                        event = replace(event, finish_reason=outcome)
            yield event
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        outcome = f"http_{status}" if type(status) is int else type(exc).__name__
        raise
    finally:
        try:
            await response.aclose()
        finally:
            await run_disk(store.record_metrics, session_id, {
                "model": redact(config.model, (config.api_key,)), "purpose": purpose,
                "elapsed": max(0.0, monotonic() - started), "outcome": outcome,
                "usage": asdict(usage) if usage is not None else None,
            })


def usage_totals(items):
    """只汇总已记录请求；任一请求字段缺失时，该汇总字段为未知。"""
    names = ("prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens")
    return {name: sum(item["usage"][name] for item in items)
            if items and all(item["usage"] is not None and item["usage"][name] is not None for item in items)
            else None for name in names}
