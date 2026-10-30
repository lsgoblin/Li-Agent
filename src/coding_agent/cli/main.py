"""CLI 入口 —— 脚手架，可以借 AI 写，但要逐行审。

命令面的东西尽量薄：参数解析、渲染、退出码。
应用组装在 coding_agent.app，运行逻辑在 agent_core.loop。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import typer

from coding_agent.app import run_task
from coding_agent.config import Config

from .render import render_error, render_not_implemented, render_state

app = typer.Typer(add_completion=False, help="终端 coding agent")


@app.callback()
def commands() -> None:
    """执行编程任务。"""


@app.command("run")
def run_command(
    task: str = typer.Argument(..., help="要 agent 完成的任务"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="agent 的工作目录"),
) -> None:
    """执行一个任务。"""
    try:
        config = Config.from_env()
        if workspace != ".":
            config = replace(config, workspace=workspace)
        state = asyncio.run(run_task(task, config))
    except NotImplementedError as exc:
        render_not_implemented(exc)
        raise typer.Exit(code=2) from exc
    except (RuntimeError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc

    render_state(state)
    raise typer.Exit(code=0 if state.finished else 1)


def main() -> None:
    app()
