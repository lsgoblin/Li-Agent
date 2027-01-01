"""实际请求指标；与完整 Agent 快照计数分开，不回灌累计 token。"""

import asyncio
from collections import Counter
from dataclasses import asdict, replace
from decimal import Decimal
from time import monotonic

from agent_ai.openai_compatible import chunk_observer

from coding_agent.host.config import PRICE_BUCKETS, Config, ModelPricing
from coding_agent.host.disk import run_disk
from coding_agent.host.security import Security
from coding_agent.host.session.export import redact


async def measured_stream(stream, messages, schemas, *, store, session_id, config, purpose):
    started = monotonic()
    usage = None
    outcome = "incomplete"
    trace = {"chunks": 0, "first": None, "last": None, "phase": "before", "errors": []}

    def observe(kind, reported):
        nonlocal usage
        # 终帧后断线仍可在独立指标保留已回报用量，不把未确认响应交给主循环。
        usage = reported
        now = max(0.0, monotonic() - started)
        if not trace["chunks"]:
            trace["first"] = now
        trace["last"] = now
        trace["chunks"] += 1
        if kind != "other" or trace["phase"] == "before":
            trace["phase"] = kind

    security = Security(store, session_id, config)
    async with security.guard("model", purpose) as request:
        owner = asyncio.current_task()
        pending = owner.cancelling()
        response = None
        completed = False
        try:
            response = stream(messages, schemas)
            while True:
                token = chunk_observer.set(observe)
                try:
                    event = await anext(response)
                except StopAsyncIteration:
                    break
                finally:
                    chunk_observer.reset(token)
                    # 部分流在关闭时吞掉 CancelledError，不能消费随后返回的工具或重试。
                    if owner.cancelling() > pending:
                        raise asyncio.CancelledError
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
            completed = True
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception as exc:
            if trace["phase"] in ("tool", "text", "reasoning"):
                exc.partial_stream = True
            cause = exc
            secrets = (config.api_key, config.api_key.strip(), *Config.export_secrets_from_env())
            while cause is not None and len(trace["errors"]) < 6:
                trace["errors"].append(redact(type(cause).__name__[:96], secrets))
                cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)
            status = getattr(exc, "status_code", None)
            outcome = f"http_{status}" if type(status) is int else trace["errors"][0]
            raise
        finally:
            try:
                if response is not None:
                    await response.aclose()
            finally:
                await security.record("model", purpose, "success" if completed else "unknown", request)
                await run_disk(store.record_metrics, session_id, {
                    "model": redact(config.model, (config.api_key,)), "purpose": purpose,
                    "elapsed": max(0.0, monotonic() - started), "outcome": outcome,
                    "stream": trace,
                    "usage": asdict(usage) if usage is not None else None,
                })


def estimate_model_cost(items, pricing: ModelPricing | None) -> tuple[Decimal | None, int, Counter[str]]:
    """只给用量和价格都足够的请求计入同模型小计。"""
    weighted = Decimal(0)
    estimated = 0
    missing: Counter[str] = Counter()
    for item in items:
        usage = item["usage"]
        if usage is None:
            missing["用量缺失"] += 1
            continue
        if pricing is None:
            missing["模型未配置单价"] += 1
            continue
        prompt = usage["prompt_tokens"]
        cache_read = usage["cache_read_tokens"]
        cache_write = usage["cache_write_tokens"]
        if prompt and (cache_read is None or cache_write is None):
            missing["缓存拆分缺失"] += 1
            continue
        # 输入为零时，根据各缓存类别是输入子集可确定它们也是零。
        read, write = cache_read or 0, cache_write or 0
        counts = dict(zip(PRICE_BUCKETS, (prompt - read - write, usage["completion_tokens"], read, write)))
        missing_rates = [key for key, count in counts.items() if count and key not in pricing.rates]
        if missing_rates:
            missing["单价缺失 " + "/".join(missing_rates)] += 1
            continue
        weighted += sum(pricing.rates[key] * count for key, count in counts.items() if count)
        estimated += 1
    return (weighted / pricing.per_tokens if pricing and estimated else None), estimated, missing


def usage_totals(items):
    """只汇总已记录请求；任一请求字段缺失时，该汇总字段为未知。"""
    names = ("prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens")
    return {name: sum(item["usage"][name] for item in items)
            if items and all(item["usage"] is not None and item["usage"][name] is not None for item in items)
            else None for name in names}
