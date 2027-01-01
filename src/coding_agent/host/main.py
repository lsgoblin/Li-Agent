
from __future__ import annotations

import asyncio
import os
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import replace, asdict
from decimal import DecimalException, Underflow, localcontext
from pathlib import Path

import typer

from coding_agent.host.version import __version__
from coding_agent.host.runtime import CompactSummaryBudgetError, resume_task, run_task, compact_session, summarize_branch, approval_details, decide_approval
from coding_agent.host.config import Config, StartupEnv, load_model_prices, project_root, startup_profile
from coding_agent.host.images import load_images
from coding_agent.host.session.store import SessionStore
from coding_agent.host.services import open_store, profile_plan
from coding_agent.host.profiles import read_profile, requested_profile
from coding_agent.host.session.export import redact
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.host.console.approval_choice import choose_approval
from coding_agent.host.console.render import approval_text, terminal_text

from coding_agent.host.console.render import render_turn_diagnostics, StreamRenderer, console, status_console, render_error, render_not_implemented, render_state, render_sessions, render_history, render_tree, render_branch_info, render_diagnostics, render_approval, render_model_length, render_retention, render_usage
from coding_agent.host.entry import entry_plan as _entry_plan, invocation, rpc_entry, terminal_entry
from coding_agent.host.console.json_events import JsonEvents
from coding_agent.host.completion import completion, completion_init
from coding_agent.host.setup import config_app, doctor, init

completion_init()
app = typer.Typer(
    add_completion=False,
    help="Li-Agent 终端编程 Agent。直接运行进入对话，脚本请指定子命令。",
    epilog='常用示例\n\nli-agent chat -w .\n\nli-agent run "解释这个项目"\n\n'
           'li-agent run --stdin\n\nli-agent sessions\n\nli-agent resume SESSION_ID',
)
app.command("doctor", rich_help_panel="配置与维护")(doctor)
app.command("init", rich_help_panel="配置与维护")(init)
app.add_typer(config_app, name="config", rich_help_panel="配置与维护")
packages_app = typer.Typer(add_completion=False, help="管理本地 wheel 资源包与可执行扩展包")
app.add_typer(packages_app, name="packages", rich_help_panel="信任与扩展")


_SESSIONS_DIR = typer.Option(None, "--sessions-dir")
_PACKAGE_SCOPE = typer.Option("user", "--scope", help="user 或 project")
_PACKAGE_WORKSPACE = typer.Option(".", "--workspace", "-w", help="项目作用域使用的工作区")
_TRUST_PROJECT = typer.Option(None, "--trust-project/--no-trust-project")
_SKILL_COMMANDS = typer.Option(None, "--skill-commands/--no-skill-commands")
_VERBOSE_TOOLS = typer.Option(False, "--verbose-tools", help="显示工具完整返回和参数")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"li-agent {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def commands(
    ctx: typer.Context,
    profile: str | None = typer.Option(None, "--profile", help="选择用户或随包启动组合"),
    install: bool = typer.Option(False, "--install-completion", help="新建补全文件并显示加载方式"),
    preview: bool = typer.Option(False, "--show-completion", help="输出补全脚本"),
    shell: str | None = typer.Option(None, "--shell", help="补全目标，默认读取 SHELL"),
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="显示版本并退出"),
) -> None:
    if ctx.resilient_parsing:
        return
    if profile is not None:
        token = requested_profile.set(profile)
        ctx.call_on_close(lambda: requested_profile.reset(token))
    if install or preview or shell is not None:
        if install == preview or ctx.invoked_subcommand is not None:
            raise typer.BadParameter("请选择一项补全操作，不能与子命令一起使用。")
        completion(shell, install)
        return
    if ctx.invoked_subcommand is not None:
        return
    with ExitStack() as stack:
        with _command_errors(stderr=True):
            entry, options = stack.enter_context(invocation(read_profile(profile)))
        if entry == "chat" and not (sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty()):
            typer.echo("需要交互式终端。管道输入请用 li-agent run --stdin，帮助请用 li-agent --help。", err=True)
            raise typer.Exit(2)
        command = ctx.command.get_command(ctx, entry)
        with command.make_context(entry, list(options), parent=ctx) as nested:
            command.invoke(nested)


def _cli_entry(profile):
    with invocation(profile) as route:
        return route


def chat(config, **options):
    frontend = terminal_entry(options.get("full_screen", False), config.harness,
                              disabled=config.disabled_plugins)
    return frontend.launch(config, **options)


def run_rpc(config):
    return rpc_entry(config.harness, disabled=config.disabled_plugins).stdio.run_rpc(config)


def run_rpc_tcp(config, listen, token):
    return rpc_entry(config.harness, disabled=config.disabled_plugins).tcp.run_rpc_tcp(config, listen, token)


@app.command("services", rich_help_panel="配置与维护")
def services_command() -> None:
    """离线检查指定启动组合的内置服务与预设，不激活模型、工具或会话。"""
    with _command_errors():
        profile = startup_profile()
        services = profile_plan(profile, "loop", "session_store", "tools", "context",
                                "model.openai", "model.responses", "model.anthropic", "model.gemini")
        typer.echo(f"profile = {profile.name}")
        for item in profile.mounts:
            paths = ", ".join(" → ".join(path) for path in item.paths)
            typer.echo(f"{item.plugin_id} ← {paths}")
        typer.echo(f"preset = {profile.preset or 'coding'}")
        for name, source in {**_entry_plan(profile).sources, **services.sources}.items():
            typer.echo(f"{name} = {source}")


@app.command("update", rich_help_panel="配置与维护")
def update() -> None:
    """检查 CLI 更新来源，不执行安装。"""
    typer.echo(f"li-agent {__version__}：未配置可信发布源，无法判断是否有更新。未联网或安装。", err=True)
    raise typer.Exit(1)


@app.command("credentials", rich_help_panel="配置与维护")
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
                                          store=store, on_event=renderer or render_turn_diagnostics)
        except StaleApprovalError:
            status_console.print("审批请求已变化，请重新核对工具和工作区。")
    return state


@contextmanager
def _command_errors(*errors, stderr=False, interrupt=False, new_task=False):
    try:
        yield
    except (errors or (RuntimeError, ValueError, OSError)) as exc:
        if new_task and isinstance(exc, NotImplementedError) and not stderr:
            render_not_implemented(exc)
        else:
            render_error(exc, stderr=stderr)
        raise typer.Exit(code=2) from exc
    except KeyboardInterrupt:
        if interrupt:
            raise typer.Exit(code=130) from None
        raise


@contextmanager
def _turn_output(config, json_events, stream, verbose_tools):
    if json_events:
        events = JsonEvents(config.api_key)
        yield events, None
        events.check_output()
        return
    renderer = StreamRenderer(config.model, verbose_tools=verbose_tools) if stream else None
    try:
        yield renderer or render_turn_diagnostics, renderer
    finally:
        if renderer is not None:
            renderer.close()


def _finish_task(state, config, renderer, json_events, verbose_tools, *, temporary=False, recover_context=False):
    if renderer is not None:
        renderer.finish(state)
    elif not json_events:
        render_state(state, show_bash_results=True, expanded_tools=verbose_tools)
    if not json_events:
        render_model_length(state, config, temporary=temporary)
    if recover_context and state.stop_reason == "context_overflow":
        output = status_console if json_events else console
        output.print("仍超出输入预算。检查用户和项目规则、技能目录及预算配置；可用 diagnose 查看已保存状态。")
    raise typer.Exit(code=0 if state.finished else 1)


@app.command("run", rich_help_panel="任务与对话")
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
    verbose_tools: bool = _VERBOSE_TOOLS,
    temporary: bool = typer.Option(False, "--temporary", help="会话记录仅保存在内存中"),
    skill: list[str] | None = typer.Option(None, "--skill", help="额外技能文件或目录，可重复"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills", help="关闭自动发现，仍加载 --skill"),
    skill_commands: bool | None = _SKILL_COMMANDS,
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills", help="仅本次决定项目技能信任"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project", help="仅本次决定项目资源信任"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions", help="仅本次决定项目可执行扩展信任"),
    image: list[str] | None = typer.Option(None, "--image", help="附加图片文件，可重复；仅限已确认支持图片的模型"),
) -> None:
    """执行一个任务。未指定输入时，从管道或重定向读取 stdin。"""
    with _command_errors(ValueError, OSError, stderr=True):
        task = _run_input(task, task_file, stdin)

    with _command_errors(stderr=json_events, interrupt=json_events, new_task=True):
        config = _runtime_config(skill, no_skills, skill_commands, trust_skills,
                                 preset=preset, permissions=permissions, approval_policy=approval_policy,
                                 session_dir=sessions_dir, max_steps=max_steps, workspace=workspace,
                                 trust_project_resources=trust_project, trust_project_extensions=trust_extensions)
        attachments = None
        if image:
            if not config.image_input_supported:
                typer.echo(
                    redact(f"当前模型 {config.model} 未确认支持图片输入；"
                           "请设置 AGENT_IMAGE_MODELS、用户模型的 imageInput，或改用支持图片的模型。",
                           (config.api_key, *Config.export_secrets_from_env())), err=True)
                raise typer.Exit(code=2)
            attachments = load_images(image)
        with _turn_output(config, json_events, stream, verbose_tools) as (on_event, renderer):
            temporary = temporary or config.harness.temporary
            options = {"store": open_store(config, temporary=True)} if temporary else {}
            if attachments:
                options["images"] = attachments
            state = asyncio.run(run_task(task, config, on_event=on_event, **options))
            if not json_events and state.stop_reason == "requires_approval" and _interactive_approvals():
                state = asyncio.run(_continue_approvals(state, config, renderer, store=options.get("store")))
    _finish_task(state, config, renderer, json_events, verbose_tools, temporary=temporary)


@app.command("resume", rich_help_panel="任务与对话")
def resume_command(
    session_id: str,
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="原轮总请求步数上限，默认不限步数"),
    recover_context: bool = typer.Option(False, "--recover-context", help="溢出时允许在发送视图中省略最新工具组过大的结果正文"),
    sessions_dir: str | None = _SESSIONS_DIR,
    stream: bool = typer.Option(True, "--stream/--no-stream", help="实时显示正文与工具状态"),
    json_events: bool = typer.Option(False, "--json", help="逐行输出 JSON 运行事件"),
    verbose_tools: bool = _VERBOSE_TOOLS,
    skill: list[str] | None = typer.Option(None, "--skill"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills"),
    skill_commands: bool | None = _SKILL_COMMANDS,
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills"),
    trust_project: bool | None = _TRUST_PROJECT,
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions"),
) -> None:
    """使用会话保存的任务和工作区继续执行。"""
    with _command_errors(stderr=json_events, interrupt=json_events):
        config = _runtime_config(skill, no_skills, skill_commands, trust_skills,
                                 preset=preset, permissions=permissions, approval_policy=approval_policy,
                                 session_dir=sessions_dir, max_steps=max_steps, session_scope=_session_scope(session_id), for_chat=True,
                                 trust_project_resources=trust_project, trust_project_extensions=trust_extensions)
        with _turn_output(config, json_events, stream, verbose_tools) as (on_event, renderer):
            options = {"recover_context": True} if recover_context else {}
            if not json_events and _interactive_approvals():
                options["offer_approval"] = True
            state = asyncio.run(resume_task(session_id, config, on_event=on_event, **options))
            if options.get("offer_approval") and state.stop_reason == "requires_approval":
                state = asyncio.run(_continue_approvals(state, config, renderer))
    _finish_task(state, config, renderer, json_events, verbose_tools, recover_context=recover_context)


@app.command("rpc", rich_help_panel="任务与对话")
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
    skill_commands: bool | None = _SKILL_COMMANDS,
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills", help="仅本次决定项目技能信任"),
    trust_project: bool | None = typer.Option(None, "--trust-project/--no-trust-project", help="仅本次决定项目资源信任"),
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions", help="仅本次决定项目可执行扩展信任"),
) -> None:
    """提供本地持久 JSONL RPC；默认使用 stdin/stdout。"""
    token = os.environ.get("AGENT_RPC_TOKEN", "") if listen is not None else ""
    with _command_errors(stderr=True, interrupt=listen is not None):
        config = _runtime_config(skill, no_skills, skill_commands, trust_skills,
                                 preset=preset, permissions=permissions, approval_policy=approval_policy,
                                 session_dir=sessions_dir, max_steps=max_steps, workspace=workspace,
                                 trust_project_resources=trust_project, trust_project_extensions=trust_extensions)
        if listen is None:
            code = run_rpc(config)
        else:
            os.environ.pop("AGENT_RPC_TOKEN", None)
            asyncio.run(run_rpc_tcp(config, listen, token))
            code = 0
    raise typer.Exit(code=code)


@app.command("chat", rich_help_panel="任务与对话")
def chat_command(
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    preset: str | None = typer.Option(None, "--preset", help="选择 Agent 预设"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="新会话工作目录"),
    session_id: str | None = typer.Option(None, "--session", help="打开已完成的会话"),
    max_steps: int | None = typer.Option(None, "--max-steps", help="每轮请求步数上限，默认不限步数"),
    sessions_dir: str | None = typer.Option(None, "--sessions-dir", help="会话存储目录"),
    verbose_tools: bool = _VERBOSE_TOOLS,
    continue_recent: bool = typer.Option(False, "--continue", "-c", help="打开当前工作区最近会话"),
    temporary: bool = typer.Option(False, "--temporary", help="会话记录仅保存在内存中"),
    full_screen: bool = typer.Option(False, "--full-screen", help="在全屏中浏览对话、工具时间线和上下文用量"),
    skill: list[str] | None = typer.Option(None, "--skill"),
    no_skills: bool | None = typer.Option(None, "--no-skills/--skills"),
    skill_commands: bool | None = _SKILL_COMMANDS,
    trust_skills: bool | None = typer.Option(None, "--trust-project-skills/--no-trust-project-skills"),
    trust_project: bool | None = _TRUST_PROJECT,
    trust_extensions: bool | None = typer.Option(None, "--trust-project-extensions/--no-trust-project-extensions"),
) -> None:
    """启动交互式多轮会话。"""
    with _command_errors(interrupt=True):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("chat 需要交互式终端；脚本请使用 run 或 resume。")
        env = StartupEnv()
        trust_scope = None

        def configure(
            selected: str | None, store: SessionStore | None = None, *, workspace_override: str | None = None,
        ) -> Config:
            return _runtime_config(
                skill, no_skills, skill_commands, trust_skills,
                preset=preset, permissions=permissions, approval_policy=approval_policy,
                workspace=workspace if workspace_override is None else workspace_override,
                session_dir=sessions_dir, max_steps=max_steps, env=env,
                session_scope=_session_scope(selected, store=store) if selected is not None else None,
                for_chat=True,
                trust_project_resources=trust_project, trust_scope=trust_scope,
                trust_project_extensions=trust_extensions,
            )

        config = configure(session_id)
        if any(override is not None for override in (trust_project, trust_extensions, trust_skills)):
            trust_scope = project_root(Path(config.workspace).resolve())
        asyncio.run(chat(config, session_id=session_id, verbose_tools=verbose_tools,
                         continue_recent=continue_recent, temporary=temporary, full_screen=full_screen, configure=configure,
                         configure_workspace=lambda path: configure(None, workspace_override=path)))


def _session_scope(session_id: str, *, store: SessionStore | None = None):
    def lookup(directory: str) -> str | None:
        try:
            sessions = store if store is not None else SessionStore(directory)
            return sessions.workspace(session_id)
        except FileNotFoundError:
            # 没有项目可加载，由命令沿用自己的参数校验与会话错误。
            return None
    return lookup


def _runtime_config(paths, disabled, commands, trusted, *, preset, permissions, approval_policy, trust_scope=None, **options):
    config = Config.from_env(trust_scope=trust_scope, **options)
    if trust_scope is not None and project_root(Path(config.workspace).resolve()) != trust_scope:
        trusted = None
    return replace(config, preset=preset, permissions=permissions, approval_policy=approval_policy,
                   skill_paths=(*config.skill_paths, *(paths or [])), **{
        name: value for name, value in (("no_skills", disabled), ("enable_skill_commands", commands),
                                       ("trust_project_skills", trusted)) if value is not None
    })


def _session_store(sessions_dir: str | None) -> SessionStore:
    return SessionStore(sessions_dir if sessions_dir is not None else Config.session_dir_from_env())


@contextmanager
def _offline_store(sessions_dir: str | None):
    with _command_errors():
        yield _session_store(sessions_dir)


def _remember_trust(workspace, allow, label, **scope):
    from coding_agent.host.skill_settings import remember_project_trust
    with _command_errors():
        root = remember_project_trust(Path(workspace), allow, **scope)
        console.print(f"项目{label}信任已记录：{root} = {allow}", markup=False)


@app.command("trust-skills", rich_help_panel="信任与扩展")
def trust_skills_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目技能信任决定"),
) -> None:
    """保存项目技能信任决定，不请求模型。"""
    _remember_trust(workspace, allow, "技能")


@app.command("trust-project", rich_help_panel="信任与扩展")
def trust_project_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目资源信任决定"),
) -> None:
    """在用户设置保存项目资源信任，不请求模型。"""
    _remember_trust(workspace, allow, "资源", resources=True)


@app.command("trust-extensions", rich_help_panel="信任与扩展")
def trust_extensions_command(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    allow: bool = typer.Option(..., "--allow/--deny", help="持久化项目可执行扩展信任决定"),
) -> None:
    """在用户设置保存项目扩展信任，不请求模型。"""
    _remember_trust(workspace, allow, "扩展", extensions=True)


@app.command("sessions", rich_help_panel="会话管理")
def sessions_command(
    sessions_dir: str | None = _SESSIONS_DIR,
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只列出指定工作区的会话"),
    archived: bool = typer.Option(False, "--archived", help="列出已归档会话"),
) -> None:
    """列出本地会话，不需要 API key。"""
    with _offline_store(sessions_dir) as store:
        render_sessions(store.summaries(workspace, archived=archived))


@app.command("prune", rich_help_panel="会话管理")
def prune_command(
    older_than: float = typer.Option(..., "--older-than", help="按最后活动时间计算的保留天数"),
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只处理指定工作区的会话"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只预览，不移动或删除"),
    limit: int | None = typer.Option(None, "--limit", help="本次最多处理的会话数"),
    purge: bool = typer.Option(False, "--purge", help="只清理 archive/ 中超过保留期的会话"),
    sessions_dir: str | None = _SESSIONS_DIR,
) -> None:
    """归档旧会话；--purge 只清理已归档会话，不请求模型。"""
    with _offline_store(sessions_dir) as store:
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
    if failed:
        raise typer.Exit(code=1)


@app.command("restore", rich_help_panel="会话管理")
def restore_command(
    session_id: str, sessions_dir: str | None = _SESSIONS_DIR,
) -> None:
    """把已归档会话恢复到活动目录，不请求模型。"""
    with _offline_store(sessions_dir) as store:
        store.restore(session_id)
        console.print(f"已恢复 {session_id}", markup=False, highlight=False)


@app.command("name", rich_help_panel="会话管理")
def name_command(
    session_id: str, name: str, sessions_dir: str | None = _SESSIONS_DIR,
) -> None:
    """修改会话显示名称，不请求模型。"""
    with _offline_store(sessions_dir) as store:
        store.set_name(session_id, name)
        render_sessions([store.describe(session_id)])


@app.command("tree", rich_help_panel="会话管理")
def tree_command(
    sessions_dir: str | None = _SESSIONS_DIR,
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="只显示指定工作区的会话"),
) -> None:
    """离线显示会话分叉树。"""
    with _offline_store(sessions_dir) as store:
        render_tree(store.summaries(workspace))


@app.command("show", rich_help_panel="会话管理")
def show_command(session_id: str, sessions_dir: str | None = _SESSIONS_DIR) -> None:
    """查看快照状态与未完成工具批次，不请求模型。"""
    with _offline_store(sessions_dir) as store:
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


@app.command("usage", rich_help_panel="会话管理")
def usage_command(session_id: str, sessions_dir: str | None = _SESSIONS_DIR) -> None:
    """离线查看会话用量及按用户配置单价估算的成本。"""
    try:
        store = _session_store(sessions_dir)
        with localcontext() as decimal_context:
            decimal_context.traps[Underflow] = True
            render_usage(store.metrics(session_id), load_model_prices())
    except DecimalException:
        render_error(ValueError("成本超出可估算的十进制范围。"), stderr=True)
        raise typer.Exit(code=2) from None
    except (RuntimeError, ValueError, OSError) as exc:
        render_error(exc)
        raise typer.Exit(code=2) from exc


@app.command("diagnose", rich_help_panel="会话管理")
def diagnose_command(session_id: str, sessions_dir: str | None = _SESSIONS_DIR,
                     security: bool = typer.Option(False, "--security", help="只输出父子会话的调用计数及安全记录 JSON")) -> None:
    """离线显示模型、上下文预算、停止原因及安全建议，不展开正文。"""
    with _offline_store(sessions_dir) as store:
        if security:
            import json
            from coding_agent.host.security import security_report
            typer.echo(json.dumps(security_report(store, session_id), separators=(",", ":")))
            return
        render_diagnostics(store.diagnostics(session_id), sessions_dir=store.root if sessions_dir is not None else None)


@app.command("approval", rich_help_panel="任务与对话")
def approval_command(
    session_id: str, decision: str | None = typer.Option(None, "--decision", help="approve / reject / cancel"),
    permissions: str = typer.Option("default", "--permissions", help="default / read-only / workspace-write / full-access"),
    approval_policy: str = typer.Option("ask", "--approval-policy", help="ask / never"),
    token: str | None = typer.Option(None, "--token", help="查看请求时得到的精确审批标识"),
    sessions_dir: str | None = _SESSIONS_DIR,
    trust_project: bool | None = _TRUST_PROJECT,
) -> None:
    """查看、明确批准或拒绝暂停的 Bash 或 MCP 请求；默认仅查看。"""
    with _command_errors():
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

    if not state.finished:
        reason = redact(state.stop_reason or "未知", (config.api_key,))
        message = ("审批已取消，任务仍暂停，可重新查看审批请求。" if decision == "cancel"
                   else f"审批后任务未完成，停止原因：{reason}。")
        status_console.print(message, markup=False, highlight=False, emoji=False)
        raise typer.Exit(code=1)


@app.command("fork", rich_help_panel="会话管理")
def fork_command(
    session_id: str, sessions_dir: str | None = _SESSIONS_DIR,
    turn: int | None = typer.Option(None, "--turn", min=1, help="从指定已完成轮次末尾分叉"),
    message: int | None = typer.Option(None, "--message", min=1, help="选择历史用户消息，待编辑后提交"),
    summary: bool = typer.Option(False, "--summary", help="显式请求模型整理源分支后续探索"),
    node: int | None = typer.Option(None, "--node", min=1, help="选择全部历史中的安全消息节点"),
    trust_project: bool | None = _TRUST_PROJECT,
) -> None:
    """从已完成会话创建独立分支；--summary 显式请求模型生成摘要。"""
    with _command_errors():
        config = None
        if summary:
            config = Config.from_env(session_dir=sessions_dir, session_scope=_session_scope(session_id),
                                     trust_project_resources=trust_project)
            sessions_dir = config.session_dir
        store = _session_store(sessions_dir)
        new_id = store.fork(session_id, turn=turn, message=message, summary=summary, node=node)
        console.print(f"session_id={new_id} parent_session_id={session_id}", markup=False)
        render_sessions([store.describe(new_id)])
        if message is not None:
            console.print(f"使用 chat --session {new_id} 取回原文并编辑提交。", markup=False)
        if config is None:
            return
        item = asyncio.run(summarize_branch(new_id, config, store=store))
        render_branch_info(store.branch_info(new_id), secrets=(config.api_key,))

    if item["error"]:
        raise typer.Exit(code=1)


@app.command("history", rich_help_panel="会话管理")
def history_command(
    session_id: str, sessions_dir: str | None = _SESSIONS_DIR,
    messages: bool = typer.Option(False, "--messages", help="列出历史用户消息及消息编号"),
    all_nodes: bool = typer.Option(False, "--all", help="列出全部消息节点及是否可继续"),
) -> None:
    """列出可分叉的已完成轮次，不请求模型。"""
    with _offline_store(sessions_dir) as store:
        if messages and all_nodes:
            raise ValueError("--messages 与 --all 只能指定一个。")
        entries = store.message_nodes(session_id) if all_nodes else store.user_history(session_id) if messages else store.history(session_id)
        render_history(entries, messages=messages, nodes=all_nodes)


@app.command("compact", rich_help_panel="会话管理")
def compact_command(
    session_id: str, focus: str = typer.Option("", "--focus", help="摘要保留重点"),
    sessions_dir: str | None = _SESSIONS_DIR,
    trust_project: bool | None = _TRUST_PROJECT,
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


@app.command("export", rich_help_panel="会话管理")
def export_command(
    session_id: str, output: str,
    sessions_dir: str | None = _SESSIONS_DIR,
) -> None:
    """将会话导出为本地 HTML 或脱敏 JSONL 文件。"""
    with _offline_store(sessions_dir) as store:
        path = store.export(session_id, output, secrets=Config.export_secrets_from_env())
        console.print(f"已导出 {path}", markup=False)


@app.command("import", rich_help_panel="会话管理")
def import_command(
    source: str, sessions_dir: str | None = _SESSIONS_DIR,
    workspace: str | None = typer.Option(None, "--workspace", "-w", help="显式设置导入会话的工作区"),
) -> None:
    """校验并导入本项目的 JSONL 日志，生成新会话 ID。"""
    with _offline_store(sessions_dir) as store:
        session_id = store.import_session(source, workspace=workspace, secrets=Config.export_secrets_from_env())
        console.print(f"已导入会话 {session_id}", markup=False)
        render_sessions([store.describe(session_id)])


@packages_app.command("install")
def packages_install(
    wheel: str = typer.Argument(..., help="本地 .whl 安装包路径"),
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
    digest: str | None = typer.Option(None, "--sha256", help="可信来源提供的 SHA-256 小写摘要"),
    public_key: str | None = typer.Option(None, "--public-key", help="独立可信的 Ed25519 PEM 公钥文件"),
    signature: str | None = typer.Option(None, "--signature", help="原始 wheel 的二进制分离签名文件"),
    executable: bool = typer.Option(False, "--executable", help="同时提取扩展入口，安装时不运行"),
) -> None:
    """安装或升级本地 wheel。"""
    from coding_agent.host.packages import install
    with _command_errors(OSError, ValueError):
        info = install(wheel, scope=scope, workspace=workspace, executable=executable, expected_sha256=digest,
                       public_key=public_key, signature=signature)
    console.print(f"已安装 {info.name} {info.active}（{info.scope}）", markup=False)


@packages_app.command("update")
def packages_update(
    name: str = typer.Argument(..., help="已安装的包名"),
    wheel: str = typer.Argument(..., help="本地 .whl 安装包路径"),
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
    digest: str | None = typer.Option(None, "--sha256", help="可信来源提供的 SHA-256 小写摘要"),
    public_key: str | None = typer.Option(None, "--public-key", help="独立可信的 Ed25519 PEM 公钥文件"),
    signature: str | None = typer.Option(None, "--signature", help="原始 wheel 的二进制分离签名文件"),
    executable: bool = typer.Option(False, "--executable", help="同时提取新版扩展入口"),
) -> None:
    """安装新版本；失败时保留原版本。"""
    from coding_agent.host.packages import update
    with _command_errors(OSError, ValueError):
        info = update(name, wheel, scope=scope, workspace=workspace, executable=executable, expected_sha256=digest,
                       public_key=public_key, signature=signature)
    console.print(f"已更新 {info.name} 到 {info.active}（{info.scope}）", markup=False)


@packages_app.command("enable")
def packages_enable(
    name: str = typer.Argument(..., help="已安装的可执行包名"),
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
) -> None:
    """选择启用包的扩展入口，加载仍需项目扩展授权。"""
    from coding_agent.host.packages import enable
    with _command_errors(OSError, ValueError):
        info = enable(name, scope=scope, workspace=workspace)
    console.print(f"已启用 {info.name} {info.active}（{info.scope}）；项目必须另获扩展授权。", markup=False)


@packages_app.command("pin")
def packages_pin(
    name: str = typer.Argument(..., help="已安装的包名"),
    version: str = typer.Argument(..., help="已安装的版本"),
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
) -> None:
    """把活动版本固定为已安装的指定版本。"""
    from coding_agent.host.packages import pin
    with _command_errors(OSError, ValueError):
        info = pin(name, version, scope=scope, workspace=workspace)
    console.print(f"已固定 {info.name} {info.active}（{info.scope}）", markup=False)


@packages_app.command("list")
def packages_list(
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
) -> None:
    """列出包名、活动版本、来源与已安装版本。"""
    from coding_agent.host.packages import list_packages
    with _command_errors(OSError, ValueError):
        packages = list_packages(scope=scope, workspace=workspace)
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
        if current is not None and current.signer_sha256:
            console.print(f"  Ed25519 公钥 SHA-256：{current.signer_sha256}", markup=False, soft_wrap=True)
        if len(info.versions) > 1:
            console.print(f"  已安装版本：{'、'.join(item.version for item in info.versions)}",
                          markup=False, highlight=False, soft_wrap=True)


@packages_app.command("remove")
def packages_remove(
    name: str = typer.Argument(..., help="已安装的包名"),
    scope: str = _PACKAGE_SCOPE,
    workspace: str = _PACKAGE_WORKSPACE,
) -> None:
    """移除包及其全部版本；其他包与用户数据不受影响。"""
    from coding_agent.host.packages import remove
    with _command_errors(OSError, ValueError):
        info = remove(name, scope=scope, workspace=workspace)
    console.print(f"已移除 {info.name}（{info.scope}）", markup=False)


def main() -> None:
    app()
