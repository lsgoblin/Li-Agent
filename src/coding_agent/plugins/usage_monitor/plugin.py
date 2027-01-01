"""只汇总宿主已记录的请求，缺失用量保持未知。"""

from collections import defaultdict

from coding_agent.host.metrics import usage_totals
from coding_agent.plugin_runtime.catalog import CommandAction


def report(items):
    if not items:
        return "当前会话尚无请求记录。"
    by_model = defaultdict(list)
    for item in items:
        by_model[item["model"]].append(item)

    def line(name, rows):
        totals = usage_totals(rows)
        elapsed = sum(row["elapsed"] for row in rows)
        prompt = totals["prompt_tokens"]
        output = totals["completion_tokens"]
        return (f"{name} · {len(rows)} 请求 · 累计 {elapsed:.2f}s · "
                f"输入 {prompt if prompt is not None else '未知'} · 输出 {output if output is not None else '未知'}")

    return "\n".join([line("会话", items), *(line(name, rows) for name, rows in sorted(by_model.items()))])


def command(args, _):
    if args:
        raise ValueError("用法：/usage")
    return CommandAction.READ_METRICS, "", None


def register(ctx):
    if ctx.commands:
        ctx.commands.register("usage", ctx.config["help"]["/usage"], command, render=report)
