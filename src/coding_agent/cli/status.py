"""输入区底栏的轻量状态；刷新时不访问磁盘。"""

from time import monotonic
from prompt_toolkit.utils import get_cwidth

from coding_agent.core.metrics import usage_totals


def number(value):
    return "?" if value is None else f"{value:,}"


def metrics_text(items):
    totals = usage_totals(items)
    latest = next((i for i in reversed(items) if i["purpose"] == "main"), None)
    usage = latest["usage"] if latest else None
    ch = (f"{usage['cache_read_tokens'] / usage['prompt_tokens']:.1%}"
          if usage and usage["cache_read_tokens"] is not None and usage["prompt_tokens"] > 0 else "?")
    prompt, output, read, write = (totals[k] for k in ("prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens"))
    uncached = prompt - read - write if all(v is not None for v in (prompt, read, write)) else None
    total = prompt + output if prompt is not None and output is not None else None
    return (f"已记录{len(items)}请求 ↑{number(prompt)} ↓{number(output)} "
            f"R/W {number(read)}/{number(write)} 未缓存 {number(uncached)} 总量 {number(total)} 最近CH {ch}")


class ChatStatus:
    def __init__(self, config):
        self.config = config
        self.model = config.model
        self.workspace = config.workspace
        self.project_only = False
        self.session = "new"
        self.phase = "空闲"
        self.active_tools = {}
        self.metrics = []
        self.started = None
        self.output_start = 0
        self.last_run = ""
        self.metric_offset = 0
        self.request = None
        self.request_usage = None

    def observe(self, event):
        if event.kind == "run_start":
            self.active_tools.clear()
            self.model = event.data.get("model", self.model)
            self.metric_offset = len(self.metrics)
            self.started = monotonic()
            self.output_start = event.data["tokens_out"]
            self.session = event.session_id[:8]
            self.phase = "准备上下文"
        elif event.kind == "retry_wait":
            self.phase = f"重试等待 {event.data['attempt']}/{event.data['max_retries']}"
        elif event.kind == "retry_end":
            self.phase = "等待模型"
        elif event.kind == "turn_start":
            self.phase = "等待模型"
            if "request" in event.data:
                self.request = event.data["request"]
                self.request_usage = None
        elif event.kind in ("message_end", "turn_end") and "request_usage" in event.data:
            self.request_usage = event.data["request_usage"]
        elif event.kind in ("text_delta", "reasoning_delta"):
            self.phase = "模型输出"
        elif event.kind == "tool_start":
            if not event.data["skipped"]:
                self.active_tools[event.data["tool_call_id"]] = event.data["tool_name"]
            self.phase = "工具：" + event.data["tool_name"]
        elif event.kind == "tool_end":
            self.active_tools.pop(event.data["tool_call_id"], None)
            active = next(iter(self.active_tools.values()), None)
            self.phase = "工具：" + active if active else "准备下一请求"
        elif event.kind == "error":
            self.phase = "错误"
        elif event.kind == "run_end":
            self.active_tools.clear()
            self.phase = "空闲" if event.data["stop_reason"] == "done" else event.data["stop_reason"]
            elapsed = monotonic() - self.started if self.started is not None else 0
            output = event.data["tokens_out"] - self.output_start
            self.last_run = f"本次执行 {elapsed:.1f}s · 已报告 out {output:,} · 平均TPS {output / elapsed:.1f} tok/s" if elapsed else ""
            self.started = None

    def text(self, width=120):
        auto = "auto" if self.config.use_summary else "manual"
        input_tokens = self.config.input_token_budget
        if self.config.output_token_reserve is not None:
            output = f"输出预留 {self.config.output_token_reserve:,}"
            short_output = f"预留 {self.config.output_token_reserve:,}"
        else:
            output = f"输出上限 {self.config.max_output_tokens:,}"
            short_output = f"出 {self.config.max_output_tokens:,}"
        budgets = f"输入预算 {input_tokens:,} | {output}"
        if get_cwidth(budgets) >= width:
            budgets = f"入 {input_tokens:,} | {short_output}"
        if width >= 60:
            metrics = metrics_text(self.metrics)
        else:
            usage = usage_totals(self.metrics)
            metrics = f"↑{number(usage['prompt_tokens'])} ↓{number(usage['completion_tokens'])} | CH见 /session"
        lines = [f"{self.phase} | {self.model} | {self.session} | {self.workspace}",
                 f"{budgets} | 摘要 {auto}" if width >= 60 else budgets, metrics]
        lines.append(self.config.permission_summary(self.project_only))
        if getattr(self, "plugin_ui", None):
            lines.extend(self.plugin_ui.lines())
        def fit(line):
            used = 0
            result = ""
            for char in line:
                char = char if char.isprintable() else " "
                used += get_cwidth(char)
                if used > max(0, width - 1):
                    return result + "…" if width > 0 else ""
                result += char
            return result
        return "\n".join(fit(line) for line in lines)
