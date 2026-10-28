"""Rich 终端展示，供 CLI 消费运行结果与后续流式事件。"""

from rich.console import Console

from agent_core.state import AgentState

console = Console()


def render_state(state: AgentState) -> None:
    console.print(f"stop_reason={state.stop_reason} steps={state.step}")
    console.print(f"tokens in={state.tokens_in} out={state.tokens_out}")


def render_not_implemented(exc: NotImplementedError) -> None:
    console.print(f"[yellow]尚未实现：{exc}[/yellow]")
    console.print("先实现 src/agent_core/loop.py 的最小闭环，见 README 的实现顺序。")


def render_error(exc: RuntimeError) -> None:
    console.print(f"[red]{exc}[/red]")
