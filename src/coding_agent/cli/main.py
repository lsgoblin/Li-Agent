"""CLI 入口 —— 脚手架，可以借 AI 写，但要逐行审。

命令面的东西尽量薄：参数解析、渲染、退出码。
应用组装在 coding_agent.app，运行逻辑在 agent_core.loop。
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import replace, asdict
from decimal import DecimalException, Underflow, localcontext
from pathlib import Path

import typer

from coding_agent.app import CompactSummaryBudgetError, resume_task, run_task, compact_session, summarize_branch, approval_details, decide_approval
from coding_agent.config import Config, StartupEnv, load_model_prices, project_root
from coding_agent.core.images import load_images
from coding_agent.core.session import SessionStore
from coding_agent.core.memory_session import MemorySessionStore
from coding_agent.core.export import redact
from coding_agent.core.approval import StaleApprovalError
from .approval_choice import choose_approval
from .render import approval_text, terminal_text

from .render import StreamRenderer, console, status_console, render_error, render_not_implemented, render_state, render_sessions, render_history, render_tree, render_branch_info, render_diagnostics, render_approval, render_model_length, render_retention, render_usage
from .chat import chat
from .json_events import JsonEvents
from .rpc import run_rpc
from .rpc_tcp import run_rpc_tcp

app = typer.Typer(add_completion=False, help="Li-Agent：终端编程助手")
packages_app = typer.Typer(add_completion=False, help="管理本地 wheel 资源包与可执行扩展包")
app.add_typer(packages_app, name="packages")


@app.callback()
def commands() -> None:
    """执行编程任务。"""


@app.command("credentials")
def credentials_command() -> None:
    """离线查看 API 凭据来源、作用域和本地配置状态。"""
    try:
        source, status = StartupEnv().api_key_status()
    except (OSError, ValueError):
        typer.echo("无法读取启动目录的 .env，凭据状态未知。", err=True)
        raise typer.Exit(code=2) from None
    typer.echo(f"AGENT_API_KEY source={source} local_status={status} endpoint_status=unknown")
    typer.echo("作用域为当前启动进程选用的模型端点，同端点下的已配置模型共用该凭据。")


def _run_input(task: str | None, task_file: Path | None, stdin: bool) -> str:
    if sum((task is not None, task_file is not None, stdin)) > 1:
        raise ValueError("TASK、--file 和 --stdin 只能选择一种。")

    if task is None:
        if task_file is not None:
            source = "任务文件"
            try:
                content = task_file.read_bytes()
            except OSError as exc:
                raise ValueError(f"无法读取任务文件：{exc}") from exc
        else:
            source = "stdin"
            if sys.stdin is None or sys.stdin.isatty():
                if stdin:
                    raise ValueError("--stdin 需要管道或重定向输入。")
                raise ValueError("缺少任务。请提供 TASK、--file PATH 或管道输入。")
            try:
                content = sys.stdin.buffer.read()
            except OSError as exc:
                raise ValueError(f"无法读取 stdin：{exc}") from exc
        try:
            task = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{source}包含无效的 UTF-8（字节位置 {exc.start}）。") from exc
    else:
        source = "TASK"

    if not task.strip():
        raise ValueError(f"{source}为空或仅含空白。")
    return task


def _interactive_approvals() -> bool:
    return bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty()
                and console.is_terminal and not console.is_dumb_terminal)


async def _continue_approvals(state, config, renderer, *, store=None):
    """等待时释放会话锁，决定时由应用层重新核对绑定。"""
    while state.stop_reason == "requires_approval":
        if renderer is not None:
            renderer.close()
        sid = state.session_id
        details = await approval_details(sid, config, store=store)
        if (details.get("approval_permissions", "default") != config.effective_permissions
                or config.approval_policy != "ask"):
            status_console.print("权限策略已变化，旧请求不能执行。请使用 approval 取消或拒绝。")
            break
        body = terminal_text(approval_text(details, config, interactive=True))
        try:
            choice = await choose_approval(body, lambda width: f"会话 {sid[:8]} · 第 {state.step} 步"[:width])
        except (EOFError, KeyboardInterrupt):
            break
        if choice not in ("approve", "reject"):
            break
        try:
            state = await decide_approval(sid, details["token"], choice, config,
                                          store=store, on_event=_skill_events(renderer))
        except StaleApprovalError:
            status_console.print("审批请求已变化，请重新核对命令与工作目录。")
    return state


@app.command("run")
def run_command(
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    task: str | None = typer.Argument(None, help="要 agent 完成的任务"),
    task_file: Path | None = typer.Option(None, "--file", help="从 UTF-8 文本文件读取任务"),
    stdin: bool = typer.Option(False, "--stdin", help="显式从管道或重定向读取 UTF-8 任务"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="agent 的工作目录"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="本轮请求步数上限，默认不限步数"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir", help="会话存储目录"),
    stream: bool = typer.Option(True, "--stream/--no-stream", help="实时显示正文与工具状态"),
    json_events: bool = typer.Option(False, "--json", help="逐行输出 JSON 运行事件"),
    verbose_tools: bool = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数"),
    temporary: bool = typer.Option(False, "--temporary", help="会话记录仅保存在内存中"),
    skill: list[str] | None = typer.Option(None, "--skill", help="额外技能文件或目录，可重复"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills", help="关闭自动发现，仍加载 --skill"),
    skill_commands: bool | None = typer.Option(None, "--skill-commands/--no-skill-commands"),
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills", help="仅本次决定项目技能信任"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project", help="仅本次决定项目资源信任"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions", help="仅本次决定项目可执行扩展信任"),
    image: list[str] | None = typer.Option(None, "--image", help="附加图片文件，可重复；仅限已确认支持图片的模型"),
) -> None:
    """执行一个任务。未指定输入时，从管道或重定向读取 stdin。"""
    try:
        task = _run_input(task, task_file, stdin)
    except (ValueError, OSError) as exc:
        render_error(exc, stderr=True)
        raise typer.Exit(code=2) from exc

    renderer = None
    try:
        config = Config.from_env(workspace=workspace, session_dir=sessions_dir, max_steps=max_steps,
                                 trust_project_resources=trust_project,
                                 trust_project_extensions=trust_extensions)
        config = _skill_options(replace(config, preset=preset, permissions=permissions, approval_policy=approval_policy), skill, no_skills, skill_commands, trust_skills)
        attachments = None
        if image:
            if not config.image_input_supported:
                typer.echo(
                    redact(f"当前模型 {config.model} 未确认支持图片输入；"
                           "请设置 AGENT_IMAGE_MODELS、用户模型的 imageInput，或改用支持图片的模型。",
                           (config.api_key, *Config.export_secrets_from_env())), err=True)
                raise typer.Exit(code=2)
            attachments = load_images(image)
        events = JsonEvents(config.api_key) if json_events else None
        if stream and not json_events:
            renderer = StreamRenderer(config.model, verbose_tools=verbose_tools)
        options = {"store": MemorySessionStore(config.session_dir)} if temporary else {}
        if attachments:
            options["images"] = attachments
        state = asyncio.run(run_task(task, config,
                                     on_event=events or _skill_events(renderer), **options))
        if not json_events and state.stop_reason == "requires_approval" and _interactive_approvals():
            state = asyncio.run(_continue_approvals(state, config, renderer, store=options.get("store")))
        if events is not None:
            events.check_output()
    except NotImplementedError as exc:
        if json_events:
            render_error(exc, redact_credentials=True, stderr=True)
        else:
            render_not_implemented(exc)
        raise typer.Exit(code=2) from exc
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True, stderr=json_events)
        raise typer.Exit(code=2) from exc
    except KeyboardInterrupt:
        if json_events:
            raise typer.Exit(code=130) from None
        raise
    finally:
        if renderer is not None:
            renderer.close()

    if renderer is not None:
        renderer.finish(state)
    elif not json_events:
        render_state(state, show_bash_results=True, expanded_tools=verbose_tools)
    if not json_events:
        render_model_length(state, config, temporary=temporary)
    raise typer.Exit(code=0 if state.finished else 1)


@app.command("resume")
def resume_command(
    session_id: str,
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="原轮总请求步数上限，默认不限步数"),
    recover_context: bool = typer.Option(False, "--recover-context", help="溢出时允许在发送视图中省略最新工具组过大的结果正文"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    stream: bool = typer.Option(True, "--stream/--no-stream", help="实时显示正文与工具状态"),
    json_events: bool = typer.Option(False, "--json", help="逐行输出 JSON 运行事件"),
    verbose_tools: bool = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数"),
    skill: list[str] | None = typer.Option(None, "--skill"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills"),
    skill_commands: bool | None = typer.Option(None, "--skill-commands/--no-skill-commands"),
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions"),
) -> None:
    """使用会话保存的任务和工作区继续执行。"""
    renderer = None
    try:
        config = Config.from_env(session_dir=sessions_dir, max_steps=max_steps,
                                 session_scope=_session_scope(session_id),
                                 for_chat=True,
                                 trust_project_resources=trust_project,
                                 trust_project_extensions=trust_extensions)
        config = _skill_options(replace(config, preset=preset, permissions=permissions, approval_policy=approval_policy), skill, no_skills, skill_commands, trust_skills)
        events = JsonEvents(config.api_key) if json_events else None
        if stream and not json_events:
            renderer = StreamRenderer(config.model, verbose_tools=verbose_tools)
        options = {"recover_context": True} if recover_context else {}
        if not json_events and _interactive_approvals():
            options["offer_approval"] = True
        state = asyncio.run(resume_task(session_id, config, on_event=events or _skill_events(renderer), **options))
        if options.get("offer_approval") and state.stop_reason == "requires_approval":
            state = asyncio.run(_continue_approvals(state, config, renderer))
        if events is not None:
            events.check_output()
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True, stderr=json_events)
        raise typer.Exit(code=2) from exc
    except KeyboardInterrupt:
        if json_events:
            raise typer.Exit(code=130) from None
        raise
    finally:
        if renderer is not None:
            renderer.close()
    if renderer is not None:
        renderer.finish(state)
    elif not json_events:
        render_state(state, show_bash_results=True, expanded_tools=verbose_tools)
    if not json_events:
        render_model_length(state, config)
    if recover_context and state.stop_reason == "context_overflow":
        output = status_console if json_events else console
        output.print("仍超出输入预算。检查用户和项目规则、技能目录及预算配置；可用 diagnose 查看已保存状态。")
    raise typer.Exit(code=0 if state.finished else 1)


@app.command("rpc")
def rpc_command(
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    listen: int | None = typer.Option(None, "--listen", min=0, max=65535,
                                     help="在 127.0.0.1 监听此 TCP 端口；0 为自动分配"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="agent 的工作目录"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="每轮请求步数上限，默认不限步数"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir", help="会话存储目录"),
    skill: list[str] | None = typer.Option(None, "--skill", help="额外技能文件或目录，可重复"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills", help="关闭自动发现，仍加载 --skill"),
    skill_commands: bool | None = typer.Option(None, "--skill-commands/--no-skill-commands"),
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills", help="仅本次决定项目技能信任"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project", help="仅本次决定项目资源信任"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions", help="仅本次决定项目可执行扩展信任"),
) -> None:
    """提供本地持久 JSONL RPC；默认使用 stdin/stdout。"""
    token = os.environ.get("AGENT_RPC_TOKEN", "") if listen is not None else ""
    try:
        config = Config.from_env(workspace=workspace, session_dir=sessions_dir, max_steps=max_steps,
                                 trust_project_resources=trust_project,
                                 trust_project_extensions=trust_extensions)
        config = _skill_options(replace(config, preset=preset, permissions=permissions, approval_policy=approval_policy), skill, no_skills, skill_commands, trust_skills)
        if listen is None:
            code = run_rpc(config)
        else:
            os.environ.pop("AGENT_RPC_TOKEN", None)
            asyncio.run(run_rpc_tcp(config, listen, token))
            code = 0
    except KeyboardInterrupt:
        if listen is None:
            raise
        raise typer.Exit(code=130) from None
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True, stderr=True)
        raise typer.Exit(code=2) from exc
    raise typer.Exit(code=code)


@app.command("chat")
def chat_command(
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="新会话工作目录"),
    session_id: str | None = typer.Option(None, "--session", help="打开已完成的会话"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="每轮请求步数上限，默认不限步数"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir", help="会话存储目录"),
    verbose_tools: bool = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数"),
    continue_recent: bool = typer.Option(False, "--continue", "-c", help="打开当前工作区最近会话"),
    temporary: bool = typer.Option(False, "--temporary", help="会话记录仅保存在内存中"),
    full_screen: bool = typer.Option(False, "--full-screen", help="在全屏中浏览对话、工具时间线和上下文用量"),
    skill: list[str] | None = typer.Option(None, "--skill"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills"),
    skill_commands: bool | None = typer.Option(None, "--skill-commands/--no-skill-commands"),
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions"),
) -> None:
    """启动交互式多轮会话。"""
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("chat 需要交互式终端；脚本请使用 run 或 resume。")
        env = StartupEnv()
        trust_scope = None

        def configure(
            selected: str | None, store: SessionStore | None = None, *, workspace_override: str | None = None,
        ) -> Config:
            config = Config.from_env(
                workspace=workspace if workspace_override is None else workspace_override,
                session_dir=sessions_dir, max_steps=max_steps, env=env,
                session_scope=_session_scope(selected, store=store) if selected is not None else None,
                for_chat=True,
                trust_project_resources=trust_project, trust_scope=trust_scope,
                trust_project_extensions=trust_extensions,
            )
            trusted = trust_skills
            if trust_scope is not None and project_root(Path(config.workspace).resolve()) != trust_scope:
                trusted = None
            return _skill_options(replace(config, preset=preset, permissions=permissions, approval_policy=approval_policy), skill, no_skills, skill_commands, trusted)

        config = configure(session_id)
        if any(override is not None for override in (trust_project, trust_extensions, trust_skills)):
            trust_scope = project_root(Path(config.workspace).resolve())
        asyncio.run(chat(config, session_id=session_id, verbose_tools=verbose_tools,
                         continue_recent=continue_recent, temporary=temporary, full_screen=full_screen, configure=configure,
                         configure_workspace=lambda path: configure(None, workspace_override=path)))
    except KeyboardInterrupt:
        raise typer.Exit(code=130) from None
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True)
        raise typer.Exit(code=2) from exc


def _session_scope(session_id: str, *, store: SessionStore | None = None):
    def lookup(directory: str) -> str | None:
        try:
            sessions = store if store is not None else SessionStore(directory)
            return sessions.workspace(session_id)
        except FileNotFoundError:
            # 没有项目可加载，由命令沿用自己的参数校验与会话错误。
            return None
    return lookup


def _skill_options(config, paths, disabled, commands, trusted):
    return replace(config, skill_paths=(*config.skill_paths, *(paths or [])), **{
        name: value for name, value in (("no_skills", disabled), ("enable_skill_commands", commands),
                                       ("trust_project_skills", trusted)) if value is not None
    })


def _skill_events(renderer):
    if renderer is not None:
        return renderer
    def observe(event):
        if event.kind == "turn_start":
            for diagnostic in event.data.get("skill_diagnostics", ()):
                console.print(f"[技能] {diagnostic}", markup=False, highlight=False)
            for diagnostic in event.data.get("extension_diagnostics", ()):
                console.print(f"[扩展] {diagnostic}", markup=False, highlight=False)
    return observe


@app.command("trust-skills")
def trust_skills_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目技能信任决定"),
) -> None:
    """在可信用户配置中保存决定，不请求模型。"""
    from coding_agent.core.skill_settings import remember_project_trust
    try:
        root = remember_project_trust(Path(workspace), allow)
        console.print(f"项目技能信任已记录：{root} = {allow}", markup=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("trust-project")
def trust_project_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目资源信任决定"),
) -> None:
    """在用户设置保存项目资源信任，不请求模型。"""
    from coding_agent.core.skill_settings import remember_project_trust
    try:
        root = remember_project_trust(Path(workspace), allow, resources=True)
        console.print(f"项目资源信任已记录：{root} = {allow}", markup=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("trust-extensions")
def trust_extensions_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目可执行扩展信任决定"),
) -> None:
    """在用户设置保存项目扩展信任，不请求模型。"""
    from coding_agent.core.skill_settings import remember_project_trust
    try:
        root = remember_project_trust(Path(workspace), allow, extensions=True)
        console.print(f"项目扩展信任已记录：{root} = {allow}", markup=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("sessions")
def sessions_command(
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只列出指定工作区的会话"),
    archived: bool = typer.Option(False, "--archived", help="列出已归档会话"),
) -> None:
    """列出本地会话，不需要 API key。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        render_sessions(store.summaries(workspace, archived=archived))
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("prune")
def prune_command(
    older_than: float = typer.Option(..., "--older-than", help="按最后活动时间计算的保留天数"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只处理指定工作区的会话"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只预览，不移动或删除"),
    limit: int | None = typer.Option(None, "--limit", help="本次最多处理的会话数"),
    purge: bool = typer.Option(False, "--purge", help="只清理 archive/ 中超过保留期的会话"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
) -> None:
    """归档旧会话；--purge 只清理已归档会话，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        plan = store.retention_plan(older_than, workspace=workspace, limit=limit, archived=purge)
        results = []
        if not dry_run:
            apply = store.purge if purge else store.archive
            for entry in plan["entries"]:
                if not entry["eligible"]:
                    continue
                try:
                    changed = apply(entry["session_id"], cutoff_ns=plan["cutoff_ns"], stamp=entry["stamp"])
                except (RuntimeError, ValueError, OSError) as exc:
                    results.append({"session_id": entry["session_id"], "ok": False, "reason": str(exc)})
                else:
                    if changed:
                        results.append({"session_id": entry["session_id"], "ok": True, "reason": ""})
        render_retention(plan, action="purge" if purge else "archive", dry_run=dry_run,
                         results=results)
        failed = any(not item["ok"] for item in results)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    if failed:
        raise typer.Exit(code=1)


@app.command("restore")
def restore_command(
    session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
) -> None:
    """把已归档会话恢复到活动目录，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        store.restore(session_id)
        console.print(f"已恢复 {session_id}", markup=False, highlight=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("name")
def name_command(
    session_id: str, name: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
) -> None:
    """修改会话显示名称，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        store.set_name(session_id, name)
        render_sessions([store.describe(session_id)])
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("tree")
def tree_command(
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只显示指定工作区的会话"),
) -> None:
    """离线显示会话分叉树。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        render_tree(store.summaries(workspace))
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("show")
def show_command(session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir")) -> None:
    """查看快照状态与未完成工具批次，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        state = store.load(session_id, allow_pending=True)
        render_diagnostics(store.diagnostics(session_id), sessions_dir=store.root if sessions_dir is not None else None)
        secrets = Config.export_secrets_from_env()
        state = replace(state, **redact(asdict(state), secrets))
        details = redact(store.describe(session_id), secrets)
        console.print(f"workspace={details['workspace'] or 'unknown'}", markup=False)
        parent = details["parent_session_id"]
        if parent:
            turn = details["parent_turn"]
            console.print(f"parent_session_id={parent} parent_turn={turn}", markup=False)
            message = details["parent_message"]
            if message is not None:
                console.print(f"parent_message={message}", markup=False)
        imported = details["imported_from_session_id"]
        if imported:
            console.print(f"imported_from_session_id={imported}", markup=False)
        render_state(state)
        render_branch_info(redact(store.branch_info(session_id), secrets))
        if details["parent_node"] is not None:
            console.print(f"parent_node={details['parent_node']}", markup=False)
        if store.navigation_pending(session_id):
            console.print("navigation：历史节点等待新的继续要求，请用 chat 打开；不能自动 resume。")
        if store.draft_prompt(session_id) is not None:
            console.print("fork_draft：历史原文尚待编辑提交，使用 chat 打开；不能自动 resume。")
        pending = redact(store.pending(session_id), secrets)
        if pending:
            names = [call["function"]["name"] for call in pending["assistant"]["tool_calls"]]
            console.print(f"pending_step={pending['step']} tools={','.join(names)}；需人工核对，禁止自动重放。", markup=False)
        if state.summary:
            console.print("summary:", state.summary, markup=False, highlight=False, emoji=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("usage")
def usage_command(session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir")) -> None:
    """离线查看会话用量及按用户配置单价估算的成本。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        with localcontext() as decimal_context:
            decimal_context.traps[Underflow] = True
            render_usage(store.metrics(session_id), load_model_prices())
    except DecimalException:
        render_error(ValueError("成本超出可估算的十进制范围。"), stderr=True)
        raise typer.Exit(code=2) from None
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("diagnose")
def diagnose_command(session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir")) -> None:
    """离线显示模型、上下文预算、停止原因及安全建议，不展开正文。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        render_diagnostics(store.diagnostics(session_id), sessions_dir=store.root if sessions_dir is not None else None)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("approval")
def approval_command(
    session_id: str, decision: str | None = typer.Option(None, "--decision", help="approve / reject / cancel"),
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    token: str | None = typer.Option(None, "--token", help="查看请求时得到的精确审批标识"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project"),
) -> None:
    """查看、明确批准或拒绝暂停的 Bash 请求；默认仅查看。"""
    try:
        if (decision is None) != (token is None) or decision not in (None, "approve", "reject", "cancel"):
            raise ValueError("决定必须为 approve/reject/cancel，并同时提供 --token。")
        env = StartupEnv()
        config = replace(Config.for_approval(env, sessions_dir), permissions=permissions, approval_policy=approval_policy)
        details = asyncio.run(approval_details(session_id, config))
        render_approval(details, config)
        if decision is None:
            return
        if decision != "cancel":
            config = Config.from_env(
                session_dir=config.session_dir, env=env,
                session_scope=lambda _: details["workspace"],
                trust_project_resources=trust_project,
            )
            config = replace(config, permissions=permissions, approval_policy=approval_policy)
        renderer = StreamRenderer(config.model if isinstance(config, Config) else "审批")
        try:
            state = asyncio.run(decide_approval(session_id, token, decision, config, on_event=renderer))
            if decision != "cancel" and state.stop_reason == "requires_approval" and _interactive_approvals():
                state = asyncio.run(_continue_approvals(state, config, renderer))
        finally:
            renderer.close()
        renderer.finish(state)
        if isinstance(config, Config):
            render_model_length(state, config)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True)
        raise typer.Exit(code=2) from exc

    if not state.finished:
        reason = redact(state.stop_reason or "未知", (config.api_key,))
        message = ("审批已取消，任务仍暂停，可重新查看审批请求。" if decision == "cancel"
                   else f"审批后任务未完成，停止原因：{reason}。")
        status_console.print(message, markup=False, highlight=False, emoji=False)
        raise typer.Exit(code=1)


@app.command("fork")
def fork_command(
    session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    turn: int | None = typer.Option(None, "--turn", min=1, help="从指定已完成轮次末尾分叉"),
    message: int | None = typer.Option(None, "--message", min=1, help="选择历史用户消息，待编辑后提交"),
    summary: bool = typer.Option(False, "--summary", help="显式请求模型整理源分支后续探索"),
    node: int | None = typer.Option(None, "--node", min=1, help="选择全部历史中的安全消息节点"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project"),
) -> None:
    """从已完成会话创建独立分支；--summary 显式请求模型生成摘要。"""
    try:
        config = None
        if summary:
            config = Config.from_env(session_dir=sessions_dir, session_scope=_session_scope(session_id),
                                     trust_project_resources=trust_project)
            sessions_dir = config.session_dir
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        new_id = store.fork(session_id, turn=turn, message=message, summary=summary, node=node)
        console.print(f"session_id={new_id} parent_session_id={session_id}", markup=False)
        render_sessions([store.describe(new_id)])
        if message is not None:
            console.print(f"使用 chat --session {new_id} 取回原文并编辑提交。", markup=False)
        if config is None:
            return
        item = asyncio.run(summarize_branch(new_id, config, store=store))
        render_branch_info(store.branch_info(new_id), secrets=(config.api_key,))
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc, redact_credentials=True)
        raise typer.Exit(code=2) from exc

    if item["error"]:
        raise typer.Exit(code=1)


@app.command("history")
def history_command(
    session_id: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    messages: bool = typer.Option(False, "--messages", help="列出历史用户消息及消息编号"),
    all_nodes: bool = typer.Option(False, "--all", help="列出全部消息节点及是否可继续"),
) -> None:
    """列出可分叉的已完成轮次，不请求模型。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        if messages and all_nodes:
            raise ValueError("--messages 与 --all 只能指定一个。")
        entries = store.message_nodes(session_id) if all_nodes else store.user_history(session_id) if messages else store.history(session_id)
        render_history(entries, messages=messages, nodes=all_nodes)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("compact")
def compact_command(
    session_id: str, focus: str = typer.Option("", "--focus", help="摘要保留重点"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project"),
) -> None:
    """主动生成历史摘要，需要模型 API。"""
    try:
        config = Config.from_env(session_dir=sessions_dir, session_scope=_session_scope(session_id),
                                 trust_project_resources=trust_project)
        state = asyncio.run(compact_session(session_id, config, focus=focus))
    except CompactSummaryBudgetError as exc:
        render_error(exc, redact_credentials=True)
        raise typer.Exit(code=1) from exc
    except (RuntimeError, ValueError, OSError, OverflowError) as exc:
        render_error(exc, redact_credentials=True)
        raise typer.Exit(code=2) from exc

    if state.summary_error:
        reason = redact(state.summary_error, (config.api_key,))
        console.print(f"压缩未完成：{reason}", markup=False)
        raise typer.Exit(code=1)
    console.print(f"压缩已保存，覆盖到历史第 {state.summary_until} 条。", markup=False)


@app.command("export")
def export_command(
    session_id: str, output: str,
    sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
) -> None:
    """将会话导出为本地 HTML 或脱敏 JSONL 文件。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        path = store.export(session_id, output, secrets=Config.export_secrets_from_env())
        console.print(f"已导出 {path}", markup=False)
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("import")
def import_command(
    source: str, sessions_dir: str | None = typer.Option(None, "--sessions-dir"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="显式设置导入会话的工作区"),
) -> None:
    """校验并导入本项目的 JSONL 日志，生成新会话 ID。"""
    try:
        store = SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())
        session_id = store.import_session(source, workspace=workspace, secrets=Config.export_secrets_from_env())
        console.print(f"已导入会话 {session_id}", markup=False)
        render_sessions([store.describe(session_id)])
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@packages_app.command("install")
def packages_install(
    wheel: str = typer.Argument(..., help="本地 .whl 安装包路径"),
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
    executable: bool = typer.Option(False, "--executable", help="同时提取扩展入口，安装时不运行"),
) -> None:
    """安装或升级本地 wheel。"""
    from coding_agent.core.packages import PackageError, install
    try:
        info = install(wheel, scope=scope, workspace=workspace, executable=executable)
    except (PackageError, OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    console.print(f"已安装 {info.name} {info.active}（{info.scope}）", markup=False)


@packages_app.command("update")
def packages_update(
    name: str = typer.Argument(..., help="已安装的包名"),
    wheel: str = typer.Argument(..., help="本地 .whl 安装包路径"),
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
    executable: bool = typer.Option(False, "--executable", help="同时提取新版扩展入口"),
) -> None:
    """安装新版本；失败时保留原版本。"""
    from coding_agent.core.packages import PackageError, update
    try:
        info = update(name, wheel, scope=scope, workspace=workspace, executable=executable)
    except (PackageError, OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    console.print(f"已更新 {info.name} 到 {info.active}（{info.scope}）", markup=False)


@packages_app.command("enable")
def packages_enable(
    name: str = typer.Argument(..., help="已安装的可执行包名"),
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
) -> None:
    """选择启用包的扩展入口，加载仍需项目扩展授权。"""
    from coding_agent.core.packages import enable
    try:
        info = enable(name, scope=scope, workspace=workspace)
    except (OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    console.print(f"已启用 {info.name} {info.active}（{info.scope}）；项目必须另获扩展授权。", markup=False)


@packages_app.command("pin")
def packages_pin(
    name: str = typer.Argument(..., help="已安装的包名"),
    version: str = typer.Argument(..., help="已安装的版本"),
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
) -> None:
    """把活动版本固定为已安装的指定版本。"""
    from coding_agent.core.packages import PackageError, pin
    try:
        info = pin(name, version, scope=scope, workspace=workspace)
    except (PackageError, OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    console.print(f"已固定 {info.name} {info.active}（{info.scope}）", markup=False)


@packages_app.command("list")
def packages_list(
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
) -> None:
    """列出包名、活动版本、来源与已安装版本。"""
    from coding_agent.core.packages import PackageError, list_packages
    try:
        packages = list_packages(scope=scope, workspace=workspace)
    except (PackageError, OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    if not packages:
        console.print("未安装扩展包。", markup=False)
        return
    for info in packages:
        current = info.version(info.active)
        source = current.source if current is not None else "?"
        missing = "" if current is not None and current.present else "（目录缺失）"
        executable = ""
        if current is not None and current.executable:
            executable = "（可执行，已启用）" if info.enabled else "（可执行，未启用）"
        console.print(f"{info.name} {info.active} {info.scope} {source}{missing}{executable}",
                      markup=False, highlight=False, soft_wrap=True)
        if len(info.versions) > 1:
            console.print(f"  已安装版本：{'、'.join(item.version for item in info.versions)}",
                          markup=False, highlight=False, soft_wrap=True)


@packages_app.command("remove")
def packages_remove(
    name: str = typer.Argument(..., help="已安装的包名"),
    scope: str = typer.Option("user", "--scope", help="user 或 project"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区"),
) -> None:
    """移除包及其全部版本；其他包与用户数据不受影响。"""
    from coding_agent.core.packages import PackageError, remove
    try:
        info = remove(name, scope=scope, workspace=workspace)
    except (PackageError, OSError, ValueError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc
    console.print(f"已移除 {info.name}（{info.scope}）", markup=False)


def main() -> None:
    app()
