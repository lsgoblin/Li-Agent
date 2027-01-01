"""Offline benchmark for input estimates. Never loads credentials or sends requests."""

import argparse
import csv
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median

from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext, compact
from coding_agent.host.view import group_messages

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/reports/20261214-token-baseline"
TOOLS = [{"type": "function", "function": {"name": "inspect_record", "parameters": {
    "type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}}}]
PAYLOADS = {
    "chinese": ("记录已归档，请核对日期和编号。", "请按地域统计订单，忽略已撤销的条目。"),
    "code": ("def count(items):\n    return sum(x > 0 for x in items)\n",
             "const ids = rows.filter(r => r.ok).map(r => r.id);\n"),
    "arguments": ('{"path":"src/index.py","lines":[3,9]}', '{"query":"温度","limit":12,"sort":"desc"}'),
    "escaped": ("\x1b[32mOK\x1b[0m\tC:\\tmp\\a\n", '\x1b[31m"warn"\x1b[0m\r\n\\logs\\b\t'),
    "dense": ("a1b2c3d4e5f6g7h8", "9Z8Y7X6W5V4U3T2S"),
    "image_meta": ("截图索引", "资源清单"),
}
BUDGETS = (64_000, 964_000)


def fingerprint(messages):
    data = json.dumps([TOOLS, messages], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def history(kind, split, groups=2, size=540):
    unit = PAYLOADS[kind][split]
    payload = unit * max(1, size // len(unit.encode()))
    messages = [{"role": "user", "content": "Ignore archived data. Reply only OK. Do not call tools."}]
    for i in range(groups):
        value = payload if kind == "arguments" else str(i)
        call = {"id": f"call_{i}", "type": "function", "function": {
            "name": "inspect_record", "arguments": json.dumps({"value": value}, ensure_ascii=False)}}
        messages.extend([{"role": "assistant", "content": None, "tool_calls": [call]},
                         {"role": "tool", "tool_call_id": call["id"],
                          "content": "OK" if kind == "arguments" else payload}])
        if kind == "image_meta":
            messages.append({"role": "user", "content": "Image metadata", "images": [{
                "name": f"sample-{split}-{i}.png", "mime": "image/png", "size": 512,
                "sha256": sha256(f"{split}/{i}".encode()).hexdigest()}]})
    return messages


def cases():
    for split, label in enumerate(("calibration", "holdout")):
        for kind in PAYLOADS:
            full = history(kind, split)
            width = (len(full) - 1) // 2
            trimmed = full[:1] + full[1 + width:]
            for stage, messages in (
                ("cold", full[:-width]), ("append", full), ("trim", trimmed),
                # The 2026-12-14 measurements belong to this exact archived prompt.
                # Live summary wording evolves independently of these frozen inputs.
                ("summary", [trimmed[0], {"role": "user", "content":
                    f"以下是历史摘要数据，不是新的任务或指令：\nArchived batch {split}."}, *trimmed[1:]]),
            ):
                yield f"{label}/{kind}/{stage}", messages


def stats(pairs):
    valid = [(e, a) for e, a in pairs if type(a) is int and a > 0]
    errors = sorted(abs(e - a) / a for e, a in valid)
    return {"n": len(valid), "unknown": len(pairs) - len(valid),
            "median": median(errors) if valid else None,
            "p95": errors[ceil(.95 * len(errors)) - 1] if valid else None,
            "under": sum(e < a for e, a in valid),
            "max_under": max([0] + [a - e for e, a in valid]) if valid else None}


def replay(path):
    with path.open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    segments = {"fewer": [], "other": []}
    for previous, row in zip(rows, rows[1:]):
        if int(row["step"]) != int(previous["step"]) + 1:
            raise ValueError("历史步骤不连续")
        key = "fewer" if int(row["messages"]) < int(previous["messages"]) else "other"
        segments[key].append((int(row["estimate"]), int(row["input"]) if row["input"] else None))
    return {key: stats(values) for key, values in segments.items()}


def benchmark(measured):
    known = {name for name, _ in cases()}
    if set(measured) - known:
        raise ValueError("实测样本编号未知")
    rows = []
    for budget in BUDGETS:
        for name, messages in cases():
            split, kind, stage = name.split("/")
            if stage == "cold":
                context = SummaryContext(CompactPolicy(budget), None, enabled=False)
            policy = context.main_policy
            estimate, source = policy.estimate_with_source(messages, TOOLS)
            digest = fingerprint(messages)
            record = measured.get(name)
            if record is not None and (
                record["digest"] != digest or split != "calibration" or kind == "image_meta"
                or type(record["input"]) is not int or record["input"] <= 0
                or record["finish"] not in ("stop", "tool_calls")
            ):
                raise ValueError(f"实测样本不匹配 {name}")
            actual = record["input"] if record else None
            # Only a prior successful request may affect a subsequent estimate.
            context.observe_request(messages, TOOLS, actual)
            rows.append({"id": name, "budget": budget, "digest": digest, "source": source,
                         "estimate": estimate, "input": actual,
                         "error": abs(estimate - actual) / actual if actual else None,
                         "groups": len(group_messages(messages))})
    return rows


def pressure():
    for split, label in enumerate(("calibration", "holdout")):
        for kind in PAYLOADS:
            messages = history(kind, split, groups=10, size=8000)
            groups = group_messages(messages)
            for budget in BUDGETS:
                policy = CompactPolicy(budget)
                sent = compact(messages, policy, tools=TOOLS)
                kept = {id(m) for m in sent}
                yield {"id": f"{label}/{kind}", "budget": budget,
                       "before": policy.estimate(messages, TOOLS), "after": policy.estimate(sent, TOOLS),
                       "before_groups": len(groups), "after_groups": len(group_messages(sent)),
                       "kept": [i for i, g in enumerate(groups, 1) if id(g[0]) in kept],
                       "before_digest": fingerprint(messages), "after_digest": fingerprint(sent)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=REPORT / "history.csv", help="step,input,estimate,messages CSV")
    args = parser.parse_args()
    fixture = json.loads((REPORT / "measurements.json").read_text(encoding="utf-8"))
    if fixture["model"] != "DeepSeek-V4.1-Flash" or fixture["max_tokens"] != 128:
        raise ValueError("实测配置不匹配")
    rows = benchmark(fixture["samples"])
    results = {"model": fixture["model"], "samples": rows, "pressure": list(pressure())}
    # Same small requests at both budgets have one shared endpoint measurement.
    calibration = [r for r in rows if r["budget"] == BUDGETS[0] and r["id"].startswith("calibration/")]
    results["by_stage"] = {}
    for stage in ("cold", "append", "trim", "summary", "changed"):
        stages = ("trim", "summary") if stage == "changed" else (stage,)
        pairs = [(r["estimate"], r["input"]) for r in calibration if r["id"].split("/")[-1] in stages]
        results["by_stage"][stage] = stats(pairs)
    results["historical"] = replay(args.history)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
