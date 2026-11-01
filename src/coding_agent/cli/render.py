"""Rich 终端展示，供 CLI 消费运行结果与后续流式事件。"""

from rich.console import Console

from agent_core.state import AgentState

console = Console()


def render_state(state: AgentState) -> None:
    if state.session_id:
        console.print(f"session_id={state.session_id}", markup=False)
    console.print(f"stop_reason={state.stop_reason} steps={state.step}")
    console.print(f"tokens in={state.tokens_in} out={state.tokens_out}")

    if not state.finished or not state.messages:
        return
    last = state.messages[-1]
    if last.get("role") != "assistant" or last.get("tool_calls"):
        return

    content = last.get("content")
    if isinstance(content, str) and content.strip():
        console.print()
        console.print(content, markup=False, highlight=False, emoji=False)


def render_not_implemented(exc: NotImplementedError) -> None:
    console.print(f"[yellow]尚未实现：{exc}[/yellow]")
    console.print("先实现 src/agent_core/loop.py 的最小闭环，见 README 的实现顺序。")


def render_error(exc: Exception) -> None:
    console.print(str(exc), style="red", markup=False, highlight=False, emoji=False)
