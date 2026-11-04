"""CLI 入口 —— 脚手架，可以借 AI 写，但要逐行审。

命令面的东西尽量薄：参数解析、渲染、退出码。
应用组装在 coding_agent.app，运行逻辑在 agent_core.loop。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import typer

from coding_agent.app import resume_task, run_task
from coding_agent.config import Config
from coding_agent.core.session import SessionStore

from .render import StreamRenderer, console, render_error, render_not_implemented, render_state

app = typer.Typer(add_completion=False, help="终端 coding agent")


@app.callback()
def commands() -> None:
    """执行编程任务。"""


@app.command("run")
def run_command(
    task: str = typer.Argument(..., help="要 agent 完成的任务"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="agent 的工作目录"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="本轮请求步数上限"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir", help="会话存储目录"),
    stream: bool = typer.Option(True, "--stream/--no-stream", help="实时显示正文与工具状态"),
    verbose_tools: bool = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数"),
) -> None:
    """执行一个任务。"""
    renderer = None
    try:
        config = Config.from_env()
        if workspace != ".":
            config = replace(config, workspace=workspace)
        if max_steps is not None:
            config = replace(config, max_steps=max_steps)
        if sessions_dir is not None:
            config = replace(config, session_dir=sessions_dir)
        renderer = StreamRenderer(config.model, verbose_tools=verbose_tools) if stream else None
        state = asyncio.run(run_task(task, config, on_event=renderer))
    except NotImplementedError as exc:
        render_not_implemented(exc)
        raise typer.Exit(code=2) from exc
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc

    if renderer is not None:
        renderer.finish(state)
    else:
        render_state(state)
    raise typer.Exit(code=0 if state.finished else 1)


@app.command("resume")
def resume_command(
    session_id: str,
    max_steps: int | None = typer.Option(None, "--max-steps", help="本轮请求步数上限，恢复沿用已用步数"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    stream: bool = typer.Option(True, "--stream/--no-stream", help="实时显示正文与工具状态"),
    verbose_tools: bool = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数"),
) -> None:
    """使用会话保存的任务和工作区继续执行。"""
    try:
        config = Config.from_env()
        if max_steps is not None:
            config = replace(config, max_steps=max_steps)
        if sessions_dir is not None:
            config = replace(config, session_dir=sessions_dir)
        renderer = StreamRenderer(config.model, verbose_tools=verbose_tools) if stream else None
        state = asyncio.run(resume_task(session_id, config, on_event=renderer))
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    if renderer is not None:
        renderer.finish(state)
    else:
        render_state(state)
    raise typer.Exit(code=0 if state.finished else 1)


@app.command("sessions")
def sessions_command(sessions_dir: str | None = typer.Option(None, "--sessions-dir")) -> None:
    """列出本地会话，不需要 API key。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        ids = store.list_sessions()
        if not ids:
            console.print("暂无会话。")
        for session_id in ids:
            try:
                state = store.load(session_id, allow_pending=True)
                console.print(f"{session_id} steps={state.step} stop_reason={state.stop_reason or 'ready'}", markup=False)
            except (RuntimeError, ValueError, OSError):
                console.print(f"{session_id} unreadable", markup=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("show")
def show_command(session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir")) -> None:
    """查看快照状态与未完成工具批次，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        state = store.load(session_id, allow_pending=True)
        console.print(f"workspace={store.workspace(session_id) or 'unknown'}", markup=False)
        render_state(state)
        pending = store.pending(session_id)
        if pending:
            names = [call["function"]["name"] for call in pending["assistant"]["tool_calls"]]
            console.print(f"pending_step={pending['step']} tools={','.join(names)}；需人工核对，禁止自动重放。", markup=False)
        if state.summary:
            console.print("summary:", state.summary, markup=False, highlight=False, emoji=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


def main() -> None:
    app()
