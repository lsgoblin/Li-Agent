"""离线对照现有字节基线、按模型估算和独立样本的端点计量。"""

import json

from .token_baseline import (BUDGETS, REPORT, TOOLS, CompactPolicy, SummaryContext, cases,
                             compact, fingerprint, group_messages, history, stats, PAYLOADS)

EVIDENCE = REPORT.parent / "20261214-token-calibration"
MODEL = "DeepSeek-V4.1-Flash"


def actual(records, name, messages, cap):
    item = records.get(name)
    if item is None:
        return None
    if (item["digest"] != fingerprint(messages) or item["max_tokens"] != cap
            or item["finish"] not in ("stop", "tool_calls")
            or type(item["input"]) is not int or item["input"] < 1):
        raise ValueError(f"计量与发送视图不匹配 {name}")
    return item["input"]


def comparison():
    fixture = json.loads((EVIDENCE / "measurements.json").read_text(encoding="utf-8"))
    if fixture["model"] != MODEL:
        raise ValueError("计量模型不匹配")
    measurements = fixture["samples"]
    rows = []
    for name, messages in cases():
        split, kind, stage = name.split("/")
        if split != "holdout":
            continue
        if stage == "cold":
            contexts = [SummaryContext(CompactPolicy(BUDGETS[0], model=model), None, enabled=False)
                        for model in ("", MODEL)]
        row = {"id": name, "groups": len(group_messages(messages))}
        for key, context in zip(("before", "after"), contexts, strict=True):
            row[key], row[key + "_source"] = context.main_policy.estimate_with_source(messages, TOOLS)
        tokens = actual(measurements, name, messages, 128)
        row["input"] = tokens
        for context in contexts:
            context.observe_request(messages, TOOLS, tokens)
        rows.append(row)

    metrics = {}
    for stage in ("cold", "append", "trim", "summary", "changed", "all"):
        stages = ("trim", "summary") if stage == "changed" else (stage,)
        subset = [r for r in rows if stage == "all" or r["id"].split("/")[-1] in stages]
        metrics[stage] = {key: stats([(r[key], r["input"]) for r in subset]) for key in ("before", "after")}

    pressure = []
    for kind in PAYLOADS:
        raw = history(kind, 1, groups=10, size=8000)
        for budget in BUDGETS:
            for key, model in (("before", ""), ("after", MODEL)):
                policy = CompactPolicy(budget, model=model)
                view = compact(raw, policy, tools=TOOLS)
                tokens = actual(measurements, f"pressure/{kind}/{key}", view, 512) if budget == BUDGETS[0] else None
                pressure.append({"kind": kind, "budget": budget, "policy": key,
                                 "raw_messages": len(raw), "raw_estimate": policy.estimate(raw, TOOLS),
                                 "messages": len(view), "groups": len(group_messages(view)),
                                 "estimate": policy.estimate(view, TOOLS), "input": tokens,
                                 "over_budget": tokens > budget if tokens else None,
                                 "digest": fingerprint(view)})
    return {"samples": rows, "metrics": metrics, "pressure": pressure}


if __name__ == "__main__":
    print(json.dumps(comparison(), indent=2))
