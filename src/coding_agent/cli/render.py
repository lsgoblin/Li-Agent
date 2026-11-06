"""Rich 终端展示，供 CLI 消费运行结果与后续流式事件。"""

import json

from rich.console import Console

from agent_core.state import AgentState
from agent_core.events import RunEvent

console = Console()
status_console = Console(stderr=True)


def render_history(entries: list[dict]) -> None:
    if not entries:
        console.print("暂无已完成的轮次。")
    for entry in entries:
        task = json.dumps(entry["task"], ensure_ascii=False)
        console.print(
            f"turn={entry['turn']} steps={entry['step']} task={task}",
            markup=False, highlight=False, emoji=False,
        )


def render_sessions(entries: list[dict]) -> None:
    if not entries:
        console.print("暂无会话。")
    for entry in entries:
        if entry.get("error"):
            console.print(f"{entry['session_id']} unreadable", markup=False)
            continue
        name = json.dumps(entry["name"], ensure_ascii=False)
        workspace = json.dumps(entry["workspace"], ensure_ascii=False)
        console.print(
            f"{entry['session_id']} name={name} workspace={workspace} "
            f"steps={entry['step']} stop_reason={entry['stop_reason']}",
            markup=False, highlight=False, emoji=False,
        )


def render_state(state: AgentState, *, show_content: bool = True) -> None:
    if state.session_id:
        console.print(f"session_id={state.session_id}", markup=False)
    console.print(f"stop_reason={state.stop_reason} steps={state.step}")
    console.print(f"tokens in={state.tokens_in} out={state.tokens_out}")

    if not show_content or not state.finished or not state.messages:
        return
    last = state.messages[-1]
    if last.get("role") != "assistant" or last.get("tool_calls"):
        return

    content = last.get("content")
    if isinstance(content, str) and content.strip():
        console.print()
        console.print(content, markup=False, highlight=False, emoji=False)


class StreamRenderer:
    """仅消费事件；不修改运行状态或执行存储操作。"""

    def __init__(self, model: str, *, verbose_tools: bool = False) -> None:
        self.model = model
        self.verbose_tools = verbose_tools
        self.message_index: int | None = None
        self.complete = False
        self.line_open = False

    def close(self) -> None:
        if self.line_open:
            console.print()
            self.line_open = False

    def status(self, text: str) -> None:
        self.close()
        status_console.print(text, markup=False, highlight=False, emoji=False, soft_wrap=True)

    def __call__(self, event: RunEvent) -> None:
        data = event.data
        if event.kind == "run_start":
            self.status(f"[准备上下文] model={self.model} session_id={event.session_id}")
        elif event.kind == "turn_start":
            for path in data.get("rule_files", ()):
                self.status(f"[项目规则] {path}")
            self.status(f"[等待模型] step={event.step}")
        elif event.kind == "text_delta":
            self.message_index = data["message_index"]
            self.complete = False
            text = data["text"]
            console.print(text, end="", markup=False, highlight=False, emoji=False, soft_wrap=True)
            if text:
                self.line_open = not text.endswith("\n")
        elif event.kind == "message_end":
            self.complete = True
            self.close()
        elif event.kind == "tool_start":
            label = "工具跳过" if data["skipped"] else "执行工具"
            args = data["arguments"]
            if not self.verbose_tools and len(args) > 160:
                args = args[:160] + "…"
            self.status(f"[{label}] {data['tool_name']} id={data['tool_call_id']} {args}")
        elif event.kind == "tool_end":
            result = data["result"]
            if result is None:
                self.status(f"[工具中断] {data['tool_name']}：结果未确认保存，请核对会话状态。")
                return
            label = ("工具跳过" if data["skipped"] else
                     "工具超时" if result.meta.get("timed_out") else
                     "工具完成" if result.ok else "工具失败")
            content = result.to_message()
            if not self.verbose_tools and len(content) > 600:
                content = content[:400] + "\n…\n" + content[-200:] + "\n（已省略；--verbose-tools 查看完整返回）"
            self.status(f"[{label}] {data['tool_name']} id={data['tool_call_id']} {data['elapsed']:.2f}s\n{content}")
        elif event.kind == "error":
            self.status(f"[运行错误] {data['stop_reason']}")
        elif event.kind == "run_end":
            if self.message_index is not None and not self.complete:
                self.status("[未完成正文] 上方分片未保存为完整消息。")
            saved = "已保存" if data["persisted"] else "本次未确认写入"
            self.status(f"[运行结束] stop_reason={data['stop_reason']}；{saved}")

    def finish(self, state: AgentState) -> None:
        self.close()
        streamed_final = self.complete and self.message_index == len(state.messages) - 1
        render_state(state, show_content=not streamed_final)


def render_not_implemented(exc: NotImplementedError) -> None:
    console.print(f"[yellow]尚未实现：{exc}[/yellow]")
    console.print("先实现 src/agent_core/loop.py 的最小闭环，见 README 的实现顺序。")


def render_error(exc: Exception) -> None:
    console.print(str(exc), style="red", markup=False, highlight=False, emoji=False)
