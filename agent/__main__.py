"""CLI 入口 —— 脚手架，可以借 AI 写，但要逐行审。

命令面的东西尽量薄：参数解析、渲染、退出码。
真正的逻辑在 loop.py。
"""

from __future__ import annotations

import asyncio
import sys

import typer
from rich.console import Console

from .config import Config
from .loop import AgentState, run

app = typer.Typer(add_completion=False, help="终端 coding agent")
console = Console()


@app.command()
def run_task(
    task: str = typer.Argument(..., help="要 agent 完成的任务"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="agent 的工作目录"),
) -> None:
    """执行一个任务。"""
    config = Config.from_env()
    if workspace != ".":
        object.__setattr__(config, "workspace", workspace)

    try:
        state: AgentState = asyncio.run(run(task, config))
    except NotImplementedError as exc:
        console.print(f"[yellow]尚未实现：{exc}[/yellow]")
        console.print("先实现 agent/loop.py 的最小闭环，见 README 的实现顺序。")
        raise typer.Exit(code=2) from exc

    console.print(f"stop_reason={state.stop_reason} steps={state.step}")
    console.print(f"tokens in={state.tokens_in} out={state.tokens_out}")
    raise typer.Exit(code=0 if state.finished else 1)


def main() -> None:
    try:
        app()
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(2)


if __name__ == "__main__":
    main()
