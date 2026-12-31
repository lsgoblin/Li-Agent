"""交互输入与会话选择，任务仍由应用层运行。"""

import asyncio
import inspect
import signal
import sys
from collections import deque
from dataclasses import replace
from collections.abc import Callable, Coroutine
from contextlib import ExitStack
from pathlib import Path
from time import monotonic
from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal, set_app
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.filters import Always, Condition
from prompt_toolkit.layout import Window, ConditionalContainer
from prompt_toolkit.formatted_text import to_formatted_text
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from rich.text import Text
from .transcript import Transcript
from .plugin_ui import ChatPluginUI
from . import plugin_view

from agent_core.state import AgentState
from coding_agent.app import run_task, submit_turn, compact_session, resume_task, summarize_branch, approval_details, decide_approval, switch_model
from coding_agent.config import Config, PERMISSIONS, project_root
from coding_agent.app import new_delegation_parent, refresh_efforts, send_child, session_config
from coding_agent.builtin.interfaces import interface
from coding_agent.core.safety import project_only
from coding_agent.core.approval import StaleApprovalError
from coding_agent.core.session import SessionStore
from coding_agent.harness.services import open_store
from coding_agent.builtin.registry import PLUGIN_COMMANDS
from coding_agent.builtin.policy import AGENTS_ID, selected as plugin_selected
from coding_agent.plugin_runtime.discovery import configured as plugin_configured
from coding_agent.core.builtin_commands import COMMANDS, COMMAND_NAMES, PROJECT_COMMANDS, visible_commands
from coding_agent.core.disk import run_disk
from coding_agent.core.export import export_text, known_keys, mask_known, redact
from coding_agent.harness.preset import apply_preset, check_required
from coding_agent.harness.workspace import shell_path
from coding_agent.core.extensions import (
    sources_current,
    ExtensionCommandContext, WorkspaceExtensions, format_extension_diagnostic, refresh_chat_extension,
)
from coding_agent.core.file_references import FileReferenceError, complete_workspace_files
from coding_agent.core.images import ImageAttachment, ImageCapabilityError, MAX_IMAGE_COUNT, load_image
from coding_agent.core.prompt_templates import PROMPT_PREFIX, discover_prompt_templates
from coding_agent.core.shell_shortcuts import add_shell_entry, format_shell_context, parse_shell_shortcut
from coding_agent.core.shell.execution import execute as execute_bash
from coding_agent.core.shell.local_bash import resolve_bash
from coding_agent.core.ui_settings import DEFAULT_UI, resolve_ui_settings

from .approval_choice import choose_approval
from .clipboard_image import load_clipboard_image
from .clipboard_text import copy_text
from .render import StreamRenderer, console, render_error, render_sessions, render_history, render_tree, render_branch_info, render_diagnostics, approval_text, model_length_notice, terminal_text
from .keys import build_keybindings
from .run_input import RunInput, subagent_args
from .subagents import manage as manage_children
from .skill_view import SkillCache, catalog_diff, format_skill_list
from .status import ChatStatus
from .sidebar import ChatSidebar, viewport_mouse
from .welcome import chat_banner, choose_start
from .model_catalog import ChatModels
from prompt_toolkit.application.current import get_app


# 内建命令来自 core.builtin_commands，扩展保留名与运行入口共用同一来源。


class CommandCompleter(Completer):
    def __init__(self, running=lambda: False, skills=None, workspace=None, commands=None):
        self.running = running
        self.skills = skills or (lambda: ())
        self.workspace = workspace
        self.templates = lambda: ()
        self.builtins = lambda: COMMANDS
        self.commands = commands or (lambda: {})

    def get_completions(self, document, complete_event):
        text = document.text
        before = document.current_line_before_cursor
        after = document.current_line_after_cursor
        command, *_ = text.lstrip().split(maxsplit=1) or [""]
        if (self.workspace is not None and (not after or after[0].isspace())
                and (not command.startswith("/") or command.startswith("/skill:")
                     or (self.running() and command in ("/steer", "/follow")))):
            for value, replaced, label in complete_workspace_files(before, self.workspace()):
                yield Completion(value, start_position=-replaced, display=label)
        if document.cursor_position != len(text):
            return
        if text.startswith(PROMPT_PREFIX) and not any(c.isspace() for c in text):
            prefix = text[len(PROMPT_PREFIX):].lower()
            for name in self.templates():
                if name.startswith(prefix) and name != prefix:
                    yield Completion(name, start_position=-len(prefix))
            return
        if text.startswith("/skill:"):
            if any(c.isspace() for c in text):
                return
            prefix = text[len("/skill:"):]
            for name, description, hidden in self.skills():
                if name.startswith(prefix) and name != prefix:
                    meta = ("隐藏 · " if hidden else "") + description
                    yield Completion(name, start_position=-len(prefix), display_meta=meta)
            return
        available = {**self.builtins(), **{
            f"/{name}": command.description for name, command in self.commands().items()
        }}
        if text in available or not text.startswith("/") or any(c.isspace() for c in text):
            return
        for name, description in available.items():
            if self.running() and name not in ("/steer", "/follow", "/pending", "/subagents", "/exit"):
                continue
            if name.startswith(text) and name != text:
                yield Completion(name, start_position=-len(text), display_meta=description)


def _skill_changes(previous, catalog) -> str:
    labels = ("新增 ", "移除 ", "正文变化 ")
    return "；".join(label + "、".join(names)
                    for label, names in zip(labels, catalog_diff(previous, catalog)) if names)


def new_prompt(ui=None, *, full_screen=False) -> PromptSession[str]:
    ui = ui or DEFAULT_UI
    view = Transcript(interactive=True, full_screen=full_screen, ui=ui)
    holder: dict[str, Any] = {}

    def get_prompt():
        return holder["prompt"]

    keys, diagnostics = build_keybindings(view, get_prompt, ui.overrides())

    prompt = PromptSession(
        "你 > ", multiline=True, key_bindings=keys,
        completer=CommandCompleter(lambda: getattr(prompt, "_stop_running", None) is not None),
        complete_while_typing=Condition(lambda: view.review_index is None and not view.show_history),
        erase_when_done=True,
        mouse_support=Condition(lambda: full_screen or view.show_history or view.has_live_tools()),
        reserve_space_for_menu=0 if full_screen else 8,
    )
    holder["prompt"] = prompt
    prompt._transcript = view
    prompt._ui_diagnostics = diagnostics

    def area_height():
        size = prompt.app.output.get_size()
        if view.review_index is not None:
            return max(1, size.rows - 4)
        if view.show_history:
            return max(1, size.rows - 5)
        return max(1, min(len(view.ansi_lines(size.columns)), size.rows - 8))

    class TranscriptControl(UIControl):
        last_click = None

        def is_focusable(self):
            return True

        def create_content(self, width, height):
            lines = list(split_lines(to_formatted_text(view.formatted(width, height))))
            return UIContent(get_line=lines.__getitem__, line_count=len(lines), show_cursor=False)

        def mouse_handler(self, event):
            if view.review_index is not None:
                return NotImplemented

            def focus_history():
                if full_screen or view.show_history:
                    prompt.layout.focus(self)

            if event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT:
                block = view.tool_at_title(event.position.y)
                previous, self.last_click = self.last_click, None
                if block is not None:
                    focus_history()
                    now = monotonic()
                    if previous and previous[0] is block and now - previous[1] <= 0.45:
                        view.toggle_tool_details(block)
                    else:
                        self.last_click = block, now
                    return None
            if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
                self.last_click = None
            return viewport_mouse(event, focus_history, view.scroll)

    control = TranscriptControl()
    prompt._transcript_control = control
    conversation = prompt.layout.container
    if full_screen:
        prompt.layout.current_control.focus_on_click = Always()
        conversation.children.insert(0, Window(control, height=Dimension(min=1, preferred=1, weight=100),
                                               wrap_lines=False))
        prompt._sidebar = ChatSidebar(prompt, conversation, control)
    else:
        area = Window(control, height=lambda: Dimension(min=1, preferred=area_height()),
                      dont_extend_height=True, wrap_lines=False)
        history_header = Window(FormattedTextControl(lambda: f" {view.history_key} 交互历史 · Esc 返回"),
                                height=1, style="reverse")
        conversation.children[0:0] = [
            ConditionalContainer(history_header, Condition(lambda: view.show_history)),
            ConditionalContainer(area, Condition(view.has_visible_content)),
        ]
    return prompt


def apply_ui(prompt, ui) -> list[str]:
    """把 UI 设置应用到已建输入区，并在真实 PromptSession 上重绑按键。

    更新主题/展示并让展示快照失效以重绘；对真实 PromptSession 用已校验的
    快捷键重建 ``app.key_bindings`` 并清掉合并注册缓存，保留缓冲区、历史与
    默认动作。测试替身无 ``_transcript`` 时安全跳过。返回按键诊断。
    """
    view = getattr(prompt, "_transcript", None)
    if view is None:
        return []
    view.ui = ui
    view.theme = ui.theme
    view.display = ui.display
    # 主题/展示变化必须让 (version, width) 缓存失效，否则界面沿用旧配色。
    view.version += 1
    view._cache = None
    diagnostics: list[str] = []
    app = getattr(prompt, "app", None)
    if app is not None:
        keys, diagnostics = build_keybindings(view, lambda: prompt, ui.overrides(), [])
        prompt.key_bindings = keys
        app.key_bindings = keys
        # _CombinedRegistry 按窗口/控件缓存合并结果，换绑定后需清缓存才生效。
        registry = getattr(getattr(app, "key_processor", None), "_bindings", None)
        cache = getattr(registry, "_cache", None)
        if cache is not None:
            cache.clear()
    return diagnostics


def _create_prompt(ui, *, full_screen=False):
    """构建输入区并把 UI 应用到实际 PromptSession。

    真实 ``new_prompt`` 接受 ``ui`` 参数，直接以目标主题/绑定创建；测试替身
    （无参可调用）退回 ``new_prompt()`` 再由 ``apply_ui`` 安全跳过。
    """
    try:
        accepts = len(inspect.signature(new_prompt).parameters) > 0
    except (TypeError, ValueError):
        accepts = False
    if full_screen:
        return new_prompt(ui, full_screen=True)
    if accepts:
        return new_prompt(ui)
    created = new_prompt()
    apply_ui(created, ui)
    return created


def check_open(store: SessionStore, session_id: str) -> AgentState:
    with store.claim(session_id):
        snapshot = store.snapshot(session_id)
        inspect_delegation = any(
            item["step"] == (snapshot.pending["step"] if snapshot.pending else snapshot.state.step)
            for item in snapshot.header["delegations"].values())
        state = snapshot.load(allow_pending=inspect_delegation)
        workspace = store.workspace(session_id)
        if (not (inspect_delegation and state.stop_reason in ("", "interrupted_tools"))
                and not state.finished and store.draft_prompt(session_id) is None and not store.navigation_pending(session_id)
                and state.stop_reason not in {"requires_approval", "model_length"}
                and not state.stop_reason.startswith("model_error:")):
            raise ValueError(f"会话尚未完成（{state.stop_reason or 'ready'}），请用 resume 恢复适用的会话。")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定。")
        return state


async def run_interruptibly[T](turn: Coroutine[Any, Any, T]) -> T | None:
    """在终端主线程中，将 Ctrl+C 转给当前轮次并等待其清理。"""
    loop = asyncio.get_running_loop()
    parent = asyncio.current_task()
    interrupted = False

    def cancel_turn() -> None:
        nonlocal interrupted
        if not task.done() and not task.cancelling():
            interrupted = task.cancel()

    def interrupt(_signum, _frame) -> None:
        loop.call_soon_threadsafe(cancel_turn)

    try:
        previous = signal.signal(signal.SIGINT, interrupt)
    except ValueError:
        turn.close()
        raise
    try:
        task = loop.create_task(turn)
        return await task
    except asyncio.CancelledError:
        if not interrupted or (parent is not None and parent.cancelling()):
            raise
        return None
    finally:
        signal.signal(signal.SIGINT, previous)


def project_manager(command: str):
    if command not in PROJECT_COMMANDS:
        raise ValueError("未知项目命令。")
    return interface(PROJECT_COMMANDS[command][0]).manage


async def chat(
    config: Config, *, session_id: str | None = None, verbose_tools: bool = False,
    continue_recent: bool = False,
    temporary: bool = False,
    full_screen: bool = False,
    configure: Callable[[str | None, SessionStore], Config] | None = None,
    configure_workspace: Callable[[str], Config] | None = None,
) -> None:
    with ExitStack() as cleanup:
        await _chat(config, session_id=session_id, verbose_tools=verbose_tools,
                    continue_recent=continue_recent, temporary=temporary, full_screen=full_screen, configure=configure,
                    configure_workspace=configure_workspace, cleanup=cleanup)


async def _chat(
    config: Config, *, session_id: str | None, verbose_tools: bool,
    continue_recent: bool, temporary: bool,
    full_screen: bool,
    configure: Callable[[str | None, SessionStore], Config] | None,
    configure_workspace: Callable[[str], Config] | None, cleanup: ExitStack,
) -> None:
    temporary = temporary or config.harness.temporary
    if temporary and (session_id is not None or continue_recent):
        raise ValueError("--temporary 需要新建临时会话。")
    store = open_store(config, temporary=temporary)
    if continue_recent:
        if session_id is not None:
            raise ValueError("--continue 与 --session 只能选择一个。")
        entries = await run_disk(store.summaries, config.workspace)
        session_id = next((entry["session_id"] for entry in entries if not entry.get("delegated_from")), None)
    offer_approval = False
    if session_id is not None:
        opened = check_open(store, session_id)
        offer_approval = opened.stop_reason == "requires_approval"
    rich_terminal = console.is_terminal and not console.is_dumb_terminal
    if full_screen and not rich_terminal:
        raise ValueError("全屏 chat 需要支持终端交互的 TTY。")
    # 欢迎页和会话回调可以重建工作区配置，但不能解除入口宿主施加的限制。
    models = ChatModels()
    await models.refresh(config, startup=True)
    config = models.apply(config)
    initial_host_plan = config.host_plan_mode
    initial_host = config
    startup_workspace = None
    default_model = config.model
    if session_id is None and rich_terminal and configure_workspace is not None:
        selection = await choose_start(config, lambda path: models.apply(configure_workspace(path)))
        if selection is None:
            return
        config, model = selection
        startup_workspace, default_model = config.workspace, config.model
        if model != default_model:
            config = replace(config, model=model, fallback_models=tuple(dict.fromkeys((default_model, *config.fallback_models))))
    base_config = config

    def resolve_preset(current, selected):
        current = replace(current, read_only=current.read_only or initial_host.read_only,
                          permission_limit=min(current.permission_limit, initial_host.permission_limit,
                                               key=PERMISSIONS.index))
        if initial_host.allowed_tools is not None:
            current = replace(current, allowed_tools=tuple(n for n in initial_host.allowed_tools
                              if current.allowed_tools is None or n in current.allowed_tools))
        if initial_host_plan or base_config.host_plan_mode:
            current = replace(current, plan_mode=True, _host_plan_mode=True)
        if selected is None:
            return apply_preset(current)
        workspace = Path(store.workspace(selected) or current.workspace)
        current = current.with_session_plan(store.plan_mode(selected))
        return apply_preset(current.for_workspace(workspace), store.preset(selected))

    config = await run_disk(resolve_preset, config, session_id)
    if rich_terminal:
        size = console.size
        console.print(chat_banner(size.width, size.height), justify="center")
    if session_id is not None:
        console.print(f"已打开会话 {session_id}", markup=False)
    if temporary:
        console.print("临时会话模式。记录保留在当前进程，可用 /export 显式导出。")
    ui = DEFAULT_UI

    def bound_workspace() -> str:
        return (store.workspace(session_id) if session_id is not None else None) or config.workspace

    def resolve_current_ui() -> list[str]:
        nonlocal ui
        fresh = resolve_ui_settings(config, bound_workspace())
        if fresh.load_failed:
            # 设置文件无法解析时保留上一份可用配置，避免把界面打回默认。
            return [f"UI 设置读取失败，保留上一份可用配置：{line}" for line in fresh.diagnostics]
        ui = fresh
        return list(fresh.diagnostics)

    def make_prompt():
        diagnostics = resolve_current_ui()
        created = _create_prompt(ui, full_screen=full_screen)
        for diagnostic in (*diagnostics, *getattr(created, "_ui_diagnostics", ())):
            if full_screen:
                created._transcript.notice(diagnostic)
            else:
                console.print(diagnostic, markup=False, highlight=False, emoji=False)
        return created

    prompt = make_prompt()
    inputs = RunInput()
    pending_images: list[ImageAttachment] = []
    shell_context: list[dict] = []
    shell_pending = False
    images_pending = False
    share_preview: str | None = None
    project_state = {name: {} for name in PROJECT_COMMANDS}

    def clear_project_state():
        for state in project_state.values():
            state.clear()

    cleanup.callback(clear_project_state)
    status = ChatStatus(config)
    skills = SkillCache(config)
    extension_runtime = WorkspaceExtensions()

    def current_model() -> str:
        return (store.selected_model(session_id) if session_id is not None else None) or config.model

    async def active_config():
        if session_id and await run_disk(store.delegated_from, session_id):
            return await run_disk(session_config, config, store, session_id)
        return replace(config, model=current_model())

    status.model = current_model()

    def image_supported() -> bool:
        return replace(config, model=current_model()).image_input_supported

    def clear_pending() -> None:
        nonlocal shell_pending, images_pending
        pending_images.clear()
        shell_context.clear()
        shell_pending = False
        images_pending = False

    async def config_for(selected: str | None) -> Config:
        if selected is None and startup_workspace is not None and configure_workspace is not None:
            updated = await run_disk(configure_workspace, startup_workspace)
        elif configure is not None:
            updated = await run_disk(configure, selected, store)
        else:
            updated = base_config
        # Reopening a session must neither restore an earlier grant nor carry a
        # chat-only elevation beyond the new host configuration.
        updated = replace(models.apply(updated), model=config.model, fallback_models=config.fallback_models,
                          auto_delegate=config.auto_delegate,
                          permissions=min(updated.permissions, config.permissions, key=PERMISSIONS.index),
                          approval_policy="never" if updated.approval_policy == config.approval_policy == "never" else "ask")
        if selected is not None and session_id is None and disabled_here:
            updated = replace(updated, disabled_plugins=(*updated.disabled_plugins, *sorted(disabled_here)))
        return await run_disk(resolve_preset, updated, selected)

    def completion_rows():
        try:
            return skills.rows(bound_workspace())
        except (OSError, ValueError, RuntimeError):
            # 补全不能把磁盘错误抛进输入循环；错误在 /skills 中如实展示。
            return ()

    def template_catalog():
        return discover_prompt_templates(replace(config, workspace=bound_workspace()))

    def template_names():
        try:
            return sorted(template_catalog()[0])
        except (OSError, RuntimeError, ValueError):
            return ()

    async def reset_prompt(*, initial=False):
        nonlocal prompt
        if not initial:
            prompt = make_prompt()
        if isinstance(prompt, PromptSession):
            if rich_terminal:
                status.transcript = prompt._transcript
                status.transcript.verbose = verbose_tools
                if full_screen:
                    prompt._sidebar.status = status
            prompt.bottom_toolbar = lambda: status.text(
                prompt._sidebar.chat_width if full_screen else get_app().output.get_size().columns)
            prompt.refresh_interval = 0.3

        if not initial:
            clear_project_state()
            refresh_extensions(reload=True)
        status.request = status.request_usage = None
        view = getattr(status, "transcript", None)
        if session_id is not None and view is not None:
            saved, status.request, status.request_usage = await run_disk(store.chat_snapshot, session_id)
            view.restore_history(saved.messages)
            if not full_screen:
                view.commit()

        completer = getattr(prompt, "completer", None)
        if isinstance(completer, CommandCompleter):
            completer.builtins = lambda: visible_commands(config)
            completer.skills = completion_rows
            completer.templates = template_names
            completer.workspace = lambda: status.workspace or config.workspace
            completer.commands = lambda: extension_runtime.commands

    await reset_prompt(initial=True)

    def commit_pending() -> None:
        """把未提交的记录一次性写入终端滚动区。"""
        view = getattr(status, "transcript", None)
        if view is None or full_screen:
            return
        if view.committed < len(view.blocks):
            console.print(view.renderable(console.width, interactive_cards=False))
        view.commit()

    def finish_response(renderer: StreamRenderer, state: AgentState) -> None:
        if full_screen:
            status.transcript.freeze_history()
        elif state.finished:
            commit_pending()
        renderer.finish(state)
        if state.stop_reason == "model_length":
            feedback(model_length_notice(status.request, state.session_id,
                                         sessions_dir=store.root, temporary=temporary, in_chat=True))

    def feedback(text: str, *, error: bool = False) -> None:
        show_notice(redact(text, (config.api_key, *Config.export_secrets_from_env())), error=error)

    def show_notice(text: str, *, error: bool = False) -> None:
        text = terminal_text(text)
        view = getattr(status, "transcript", None)
        if view is not None:
            view.notice(text)
        elif error:
            render_error(ValueError(text))
        else:
            console.print(text, markup=False, highlight=False, emoji=False)

    def display(action, *args, **kwargs):
        if not full_screen:
            action(*args, **kwargs)
            return
        with console.capture() as captured:
            action(*args, **kwargs)
        text = Text.from_ansi(captured.get()).plain.rstrip()
        if text:
            feedback(text)

    def print_chat(*args, **kwargs):
        display(console.print, *args, **kwargs)

    inputs.notify = print_chat
    child_queue = deque()

    async def send_to_child(child, text, **options):
        def update(result):
            feedback(result.content)

        result = await run_interruptibly(inputs.run(send_child(
            session_id, child, text, config, store=store, choose_child_approval=child_approval,
            extension_runtime=extension_runtime, on_update=update, **options,
        ), prompt))
        if result is None:
            feedback("定向委派已中止，请核对 /subagents 和未决工具。")
        else:
            feedback(result.to_message(), error=not result.ok)

    async def subagents(args, *, running=False):
        nonlocal config, session_id
        try:
            if args[:2] == ["group", "start"]:
                from ..app import send_group
                from .subagents import group_items, group_summary

                if running:
                    raise ValueError("请等待父任务结束后启动任务组。")
                if not plugin_selected(config, AGENTS_ID):
                    raise ValueError(f"{AGENTS_ID} 未启用")
                items = group_items(args)
                if session_id is None:
                    session_id = await run_disk(new_delegation_parent, config, store)
                result = await run_interruptibly(inputs.run(send_group(
                    session_id, items, config, store=store, extension_runtime=extension_runtime,
                    on_update=feedback,
                ), prompt))
                if result is None:
                    feedback("任务组已中止，请用 /subagents group 核对。")
                else:
                    feedback(group_summary(result, details=True), error=result["status"] != "succeeded")
                return
            if not plugin_selected(config, "builtin.subagent"):
                # Only an existing parent can request historical records or cleanup.
                operation = args[0] if args else ""
                if (session_id is None or operation in {"auto", "start", "send", "steer", "follow", "deliver",
                                                        "role", "roles", "models"}
                        or args[:2] == ["group", "deliver"]):
                    raise ValueError("builtin.subagent 未启用")
            if args[:1] == ["auto"]:
                if len(args) > 1:
                    if running or args[1:] not in (["on"], ["off"]):
                        raise ValueError("请在空闲时使用 /subagents auto on 或 off。")
                    config = replace(config, auto_delegate=args[1] == "on")
                feedback("自动委派已开启。" if config.auto_delegate else "自动委派已关闭，仍可使用 /subagents start。")
                return
            if args[:1] == ["start"]:
                if running:
                    raise ValueError("请等待父任务结束后新建子任务。")
                if not (len(args) == 3 and args[2] != "--model" or len(args) == 5 and args[2] == "--model"):
                    raise ValueError("用法：/subagents start 角色 [--model 模型] 任务")
                if session_id is None:
                    session_id = await run_disk(new_delegation_parent, config, store)
                await send_to_child(None, args[-1], role=args[1], model=args[3] if len(args) == 5 else None)
                return
            if args[:1] in (["send"], ["steer"], ["follow"]):
                if not session_id or len(args) != 3 or not args[2].strip():
                    raise ValueError("请在父会话输入 /subagents send、steer 或 follow，后接子会话 ID 和消息。")
                action, child, text = args
                if action == "send":
                    if running:
                        raise ValueError("请等待父任务结束，或用 /subagents follow ID 消息 排队。")
                    await send_to_child(child, text)
                    return
                if not running:
                    raise ValueError("仅运行中可调整或排队，空闲时请用 /subagents send ID 消息。")
                if action == "follow":
                    row, = await interface("builtin.subagent").list_children(store, session_id, child)
                    if row["status"] not in ("running", "waiting_approval"):
                        raise ValueError("该子任务未在当前聊天中运行。")
                    ahead = sum(item[1] == child for item in child_queue)
                    child_queue.append((session_id, child, row["turn"] + ahead, text))
                    feedback("子任务追问已排队，父任务正常完成后发送。")
                    return
            # 子任务已按字段脱敏。再次全文替换会破坏可复制的会话 ID。
            view = replace(config, model=current_model()) if args == ["models"] else config
            show_notice(await manage_children(args, store, session_id, view, extension_runtime, running=running))
        except (ValueError, RuntimeError, OSError) as exc:
            feedback(str(exc), error=True)

    inputs.subagents = subagents

    async def child_approval(child_id: str, details: dict) -> str | None:
        if not rich_terminal or not isinstance(prompt, PromptSession):
            return None
        status.phase = "子 Agent 等待审批"
        body = f"子 Agent 会话 {child_id}\n" + approval_text(details, config, interactive=True)
        try:
            with set_app(prompt.app):
                async with in_terminal():
                    return await choose_approval(terminal_text(body), status.text, child=True)
        except EOFError:
            raise asyncio.CancelledError() from None

    async def apply_approval(selected_session: str, token: str, choice: str) -> None:
        nonlocal offer_approval
        renderer = StreamRenderer(status.model, verbose_tools=verbose_tools, chat_status=status, ui=ui)
        try:
            state = await run_interruptibly(inputs.run(decide_approval(selected_session, token, choice, config,
                store=store, on_event=renderer, extension_runtime=extension_runtime,
                choose_child_approval=child_approval), prompt))
        except BaseException:
            renderer.close()
            raise
        if state is None:
            renderer.close()
            feedback("审批操作已中止；请查看 /session，未决工具禁止重放。")
        else:
            status.metrics = await run_disk(store.metrics, selected_session)
            finish_response(renderer, state)
            offer_approval = state.stop_reason == "requires_approval"
            feedback("本次审批决定已处理；当前状态：" + state.stop_reason + "。")
        if inputs.steering or inputs.followups:
            inputs.pending()
            print_chat("审批操作后的排队消息仍保留，可用 /take 取回再提交。")

    plugin_ui = ChatPluginUI(feedback) if rich_terminal and sys.stdin.isatty() and isinstance(prompt, PromptSession) else None
    status.plugin_ui = plugin_ui
    if plugin_ui:
        cleanup.callback(plugin_ui.close)

    disabled_here = set()
    load_errors = []
    load_ms = 0.0

    def refresh_extensions(*, reload: bool = False) -> None:
        nonlocal extension_runtime, load_ms
        started = monotonic()
        root = project_root(Path(bound_workspace()).resolve())
        extension_config = config.for_workspace(Path(bound_workspace()))
        extension_runtime, diagnostics = refresh_chat_extension(
            extension_runtime, extension_config, root=root, reserved_commands=COMMAND_NAMES, reload=reload)
        if reload:
            load_ms = (monotonic() - started) * 1000
            load_errors.clear()
        load_errors.extend(format_extension_diagnostic(d) for d in diagnostics if d.kind != "info")
        del load_errors[:-100]
        try:
            check_required(extension_config, extension_runtime)
        except ValueError:
            if plugin_ui:
                plugin_ui.close()
            raise
        if plugin_ui:
            plugin_ui.attach(extension_runtime, prompt, ui, full_screen)
        for diagnostic in diagnostics:
            feedback(format_extension_diagnostic(diagnostic))

    async def resources(command, args):
        nonlocal ui, config
        reload_all = command == "/reload"
        if command == "/skills":
            if args and args != ["refresh"]:
                raise ValueError("用法：/skills [refresh]")
        elif args:
            raise ValueError(f"用法：{command}")

        if command != "/prompts":
            workspace = await run_disk(store.workspace, session_id) if session_id is not None else config.workspace
            if not workspace:
                raise ValueError("会话缺少有效工作区绑定。")
            if reload_all:
                clear_project_state()
                if session_id is None:
                    config = await run_disk(apply_preset, replace(config, preset_digest=None))
                    skills.config = config
                fresh = resolve_ui_settings(config, workspace)
                if fresh.load_failed:
                    feedback("UI 设置读取失败，保留上一份可用配置：" + "；".join(fresh.diagnostics))
                elif fresh.fingerprint() == ui.fingerprint():
                    feedback("UI 设置无变化。")
                else:
                    ui = fresh
                    for diagnostic in apply_ui(prompt, ui):
                        feedback(diagnostic)
                    feedback("已应用 UI 设置。")
                if not fresh.load_failed:
                    for diagnostic in fresh.diagnostics:
                        feedback(diagnostic)
            scan = skills.reload if reload_all else skills.refresh if args else skills.catalog_for
            try:
                catalog = await run_disk(scan, workspace)
            except (OSError, ValueError, RuntimeError) as exc:
                if not reload_all:
                    raise ValueError(f"技能列表读取失败：{exc}") from exc
                feedback(f"技能重载失败，保留上一份快照：{exc}")
            else:
                changes = None
                if (reload_all or args) and skills.previous is not None and skills.previous_workspace == str(Path(workspace).resolve()):
                    changes = _skill_changes(skills.previous, catalog)
                if reload_all:
                    if changes is None:
                        changes = f"{len(catalog.skills)} 个。"
                    feedback("技能已重载：" + changes if changes else "技能无变化。")
                else:
                    for line in format_skill_list(catalog, console.width, workspace=workspace):
                        print_chat(line, markup=False, highlight=False, emoji=False)
                    if changes is not None:
                        text = "与上次快照相比：" + changes if changes else "与上次快照一致。"
                        print_chat(text, markup=False, highlight=False, emoji=False)
                    print_chat("查看与刷新只读磁盘，不请求模型、不执行技能；技能修改在下一轮或 refresh 后生效。", markup=False, highlight=False, emoji=False)
                    return
        try:
            templates, diagnostics = await run_disk(template_catalog)
        except (OSError, ValueError, RuntimeError) as exc:
            if not reload_all:
                raise
            feedback(f"模板刷新失败，保留上一份可用模板：{exc}")
        else:
            if reload_all:
                feedback(f"提示模板 {len(templates)} 个。")
            elif not templates:
                feedback("暂无可用提示模板。")
            else:
                for name, path in sorted(templates.items()):
                    feedback(f"{PROMPT_PREFIX}{name} · {path}")
            for diagnostic in diagnostics:
                feedback(diagnostic)
        if reload_all:
            refresh_extensions(reload=True)
            print_chat("重载在空闲时生效，不请求模型；运行中的轮次不受影响。", markup=False, highlight=False, emoji=False)

    def shutdown_extensions() -> None:
        for diagnostic in extension_runtime.cleanup():
            feedback(format_extension_diagnostic(diagnostic))

    cleanup.callback(shutdown_extensions)

    async def run_shell_shortcut(kind: str, command: str) -> None:
        """复用受控 Bash 执行；ASK/DENY 不执行，!! 不进入上下文。"""
        from coding_agent.plugin_runtime.permissions import check_tool
        from coding_agent.plugin_runtime.hooks import decide
        from coding_agent.core.extensions import can_borrow_extensions
        try:
            refresh_extensions()
        except (OSError, RuntimeError, ValueError) as exc:
            feedback(str(exc), error=True)
            return
        bound = (await active_config()).for_workspace(Path(bound_workspace()))
        if not await check_tool(bound, extension_runtime, "bash", {"command": command}):
            feedback("当前工具权限禁止执行命令", error=True)
            return
        try:
            shell = str(await run_disk(resolve_bash, shell_path(config)))
            result = await execute_bash(
                command, workspace_root=bound_workspace(), shell_path=shell, _output_keys=known_keys(bound),
                permissions=bound.effective_permissions, approval_policy=bound.approval_policy,
                project_only=status.project_only,
                fallback_encoding=config.bash_fallback_encoding, options=config.bash_options,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            feedback(f"本地 shell 无法执行：{exc}", error=True)
            return
        meta = result.meta or {}
        if meta.get("requires_approval"):
            feedback("该命令需要审批，未执行。可在普通任务中让模型请求 Bash 并显式决定。", error=True)
            return
        if meta.get("decision") == "deny":
            feedback("该命令被安全策略拒绝，未执行。", error=True)
            return
        if ((extension_runtime.active and not await run_disk(can_borrow_extensions, extension_runtime, bound))
                or not await decide(extension_runtime, "after_tool_call", tool_name="bash", result=result)):
            feedback("插件策略未允许展示或保存命令结果。", error=True)
            return
        marker = "!!" if kind == "local" else "!"
        command = mask_known(command, known_keys(bound))
        print_chat(terminal_text(f"{marker} {command}"), markup=False, highlight=False, emoji=False)
        print_chat(terminal_text(result.content), markup=False, highlight=False, emoji=False)
        if kind == "local":
            print_chat("!! 仅本地显示，未加入会话或模型上下文。", markup=False, highlight=False, emoji=False)
            return
        if meta.get("cancelled"):
            feedback("命令已中止，结果未确认，未加入下一次模型上下文。", error=True)
            return
        add_shell_entry(shell_context, command, result.content, ok=bool(result.ok))
        feedback(f"已加入下一次普通消息的模型上下文（当前 {len(shell_context)} 条）。")
    refresh_extensions(reload=True)

    console.print("Enter 提交 · Ctrl+J 换行 · Ctrl+X Ctrl+E 外部编辑器 · Ctrl+C 停止当前任务 · /help 查看命令", markup=False)
    console.print("运行中输入可调整方向；/follow <消息> 排队后续任务；/pending 查看未消费输入。", markup=False)
    console.print("空闲时 ! 命令进入下一次模型上下文，!! 只本地显示；/image 附加图片，/paste-image 读取 Windows 剪贴板。", markup=False)
    if getattr(status, "transcript", None) is not None:
        view = status.transcript
        history_hint = "" if full_screen else f" · {view.history_key} 交互历史"
        console.print(f"双击标题展开 / 收起 · PageUp/PageDown 浏览消息{history_hint} · {view.review_key} 审阅编辑 Diff", markup=False)

    while True:
        try:
            if inputs.exit_requested:
                commit_pending()
                return
            if child_queue:
                parent, child, expected, text = child_queue.popleft()
                try:
                    row, = await interface("builtin.subagent").list_children(store, parent, child)
                    if parent != session_id or not row["reusable"] or row["turn"] != expected:
                        raise ValueError("子任务未正常完成或轮次已变化，未发送排队追问。")
                    await send_to_child(child, text)
                except (RuntimeError, ValueError, OSError) as exc:
                    feedback(str(exc), error=True)
                continue
            status.config = config
            status.project_only = bool(session_id and project_only((await run_disk(store.load, session_id, allow_pending=True)).messages))
            status.session = session_id[:8] if session_id else "new"
            if session_id:
                model, status.workspace, status.metrics, draft_prompt = await run_disk(store.chat_status, session_id)
                status.model = model or config.model
            else:
                status.model, status.workspace, status.metrics = config.model, config.workspace, []
                draft_prompt = None
            if offer_approval:
                offer_approval = False
                if not rich_terminal or not isinstance(prompt, PromptSession):
                    feedback("工具请求已暂停。当前终端无法显示审批面板。")
                elif session_id is not None:
                    try:
                        details = await approval_details(session_id, config, store=store)
                        if (details.get("approval_permissions", "default") != config.effective_permissions
                                or config.approval_policy != "ask"):
                            raise ValueError("权限策略已变化，旧请求不能执行。请使用 approval 取消或拒绝。")
                        commit_pending()
                        status.phase = "等待审批"
                        choice = await choose_approval(terminal_text(approval_text(details, config, interactive=True)),
                                                       status.text)
                        await apply_approval(session_id, details["token"], choice)
                        if inputs.exit_requested:
                            commit_pending()
                            return
                        continue
                    except StaleApprovalError:
                        feedback("审批请求已变化，请核对更新后的工具和工作区。", error=True)
                        offer_approval = True
                        continue
                    except (RuntimeError, ValueError, OSError) as exc:
                        feedback(str(exc), error=True)
            if session_id is not None and not inputs.draft:
                inputs.draft = draft_prompt or ""
            if inputs.draft:
                draft, inputs.draft = inputs.draft, ""
                message = await prompt.prompt_async(default=draft)
            else:
                message = await prompt.prompt_async()
        except EOFError:
            if inputs.steering or inputs.followups:
                inputs.pending()
            commit_pending()
            return
        except KeyboardInterrupt:
            # 空闲时 Ctrl+C 清掉当前输入。
            share_preview = None
            for state in project_state.values():
                state.pop("pending", None)
            continue
        if isinstance(message, tuple) and plugin_ui:
            key, inputs.draft = message
            try:
                refresh_extensions()
                if key in plugin_ui.shortcuts:
                    _, callback = plugin_ui.shortcuts[key]
                    result = callback()
                    if inspect.isawaitable(result):
                        await result
            except (Exception, SystemExit) as exc:
                feedback(f"插件快捷键失败：{type(exc).__name__}", error=True)
            continue
        stripped = message.strip()
        if not stripped:
            continue
        if full_screen:
            status.transcript.top = None
        if "\n" in stripped or stripped.split() != ["/share", "copy"]:
            share_preview = None
        commit_pending()
        shortcut = parse_shell_shortcut(stripped)
        if shortcut is not None:
            kind, command = shortcut
            if not command:
                feedback("用法：! <命令> 或 !! <命令>", error=True)
            else:
                await run_shell_shortcut(kind, command)
            continue
        resume_current = False
        try:
            if stripped.split() == ["/plugins", "reload"]:
                stripped = "/reload"
            first_word = stripped.split(maxsplit=1)[0]
            if first_word not in {"/reload", "/exit", "/new", "/open"}:
                refresh_extensions()
            if first_word in PROJECT_COMMANDS:
                # 多行输入也按本地命令处理，避免笔记或检索材料落入普通对话。
                command_state = project_state[first_word]
                try:
                    if len(stripped.splitlines()) > 1:
                        raise ValueError("请单行输入项目命令。")
                    if config.execution_stopped():
                        raise ValueError("宿主已停用执行。")
                    if status.project_only or (session_id and await run_disk(store.delegated_from, session_id)):
                        raise ValueError("当前会话不允许使用项目记忆或知识库。")
                    bound = await active_config()
                    await run_disk(bound.check_workspace_binding)
                    owner, _ = PROJECT_COMMANDS[first_word]
                    if not plugin_configured(bound, owner):
                        raise ValueError(f"{owner} 未启用")
                    manage = project_manager(first_word)
                    notice = await run_interruptibly(manage(
                        stripped[len(first_word):].lstrip(), config=bound, store=store,
                        session_id=session_id, temporary=temporary, state=command_state,
                    ))
                    if notice is None:
                        command_state.pop("pending", None)
                        feedback("项目命令已中止，请核对结果。")
                    else:
                        feedback(mask_known(notice, known_keys(bound)))
                except (ValueError, OSError, RuntimeError) as exc:
                    # 取消本次确认，保留临时 Chat 已建好的内存索引。
                    command_state.pop("pending", None)
                    feedback(mask_known(str(exc), known_keys(config)), error=True)
                continue
            # 队列入口也要先识别多行输入，避免携带项目命令的原文直接进入模型。
            if first_word in {"/steer", "/follow"}:
                inputs.accept(stripped)
                continue
            if first_word == "/subagents":
                await subagents(subagent_args(stripped))
                continue
            if stripped.startswith("/") and not stripped.startswith(("/skill:", PROMPT_PREFIX)) and "\n" not in stripped:
                command, *args = stripped.split()
                raw_arg = stripped[len(command):].lstrip()
                if command == "/permissions":
                    if len(args) > 2:
                        raise ValueError("用法：/permissions [模式 [ask|never]]")
                    if args:
                        if session_id and (await run_disk(store.load, session_id)).stop_reason == "requires_approval":
                            raise ValueError("请先处理或取消待审批请求，再切换权限。")
                        candidate = replace(config, permissions=args[0],
                                            approval_policy=args[1] if len(args) == 2 else config.approval_policy)
                        elevate = (PERMISSIONS.index(candidate.permissions) > PERMISSIONS.index(config.permissions)
                                   or candidate.approval_policy != config.approval_policy)
                        if elevate:
                            if not rich_terminal or not sys.stdin.isatty():
                                raise ValueError("提权或更改审批需要交互终端，请使用启动参数。")
                            feedback(f"请求 {candidate.permissions} / {candidate.approval_policy}。"
                                     "full-access 可读写区外，配合 never 自动执行 ASK。输入 YES 确认，其他输入取消。")
                            try:
                                confirmed = await prompt.prompt_async()
                            except (KeyboardInterrupt, EOFError):
                                confirmed = ""
                            if confirmed != "YES":
                                feedback("已取消，权限未变。")
                                continue
                        clear_project_state()
                        config = candidate
                        skills = SkillCache(config)
                        refresh_extensions(reload=True)
                    feedback(config.permission_summary(status.project_only))
                    continue
                if command not in COMMANDS:
                    custom = extension_runtime.commands.get(command[1:])
                    if custom is None:
                        raise ValueError("未知命令，输入 /help 查看可用命令。")
                    if config.execution_stopped() or not await run_disk(
                            sources_current, extension_runtime):
                        feedback("宿主已停用或扩展入口已变化，请检查授权并重新加载。", error=True)
                        continue
                    try:
                        result = custom.handler(ExtensionCommandContext(
                            args=raw_arg, workspace=bound_workspace(), session_id=session_id))
                        if inspect.isawaitable(result):
                            result = await result
                    except (Exception, SystemExit) as exc:
                        feedback(f"扩展命令执行失败：{type(exc).__name__}", error=True)
                    else:
                        if isinstance(result, str) and result:
                            feedback(result)
                    continue
                if command in PLUGIN_COMMANDS:
                    from coding_agent.builtin.commands import dispatch
                    updated, notice, request = await run_disk(dispatch, command, args, config, store, session_id)
                    feedback(notice)
                    if updated is not config:
                        clear_project_state()
                        config = updated
                        skills = SkillCache(config)
                        refresh_extensions(reload=True)
                    if request:
                        inputs.draft = request
                    continue
                if command == "/plugins" and args != ["doctor"]:
                    if not args or (len(args) == 2 and args[0] == "info"):
                        feedback(await run_disk(plugin_view.describe, config, extension_runtime, args[1] if args else None))
                    elif len(args) == 2 and args[0] in ("enable", "disable"):
                        key, enable = args[1], args[0] == "enable"
                        updated = await run_disk(plugin_view.toggle, config, extension_runtime, key, enable,
                                                 disabled_here, session_id)
                        if updated is not config:
                            clear_project_state()
                            config = updated
                            if enable:
                                disabled_here.discard(key)
                            else:
                                disabled_here.add(key)
                            skills = SkillCache(config)
                            refresh_extensions(reload=True)
                        feedback(await run_disk(plugin_view.describe, config, extension_runtime, key))
                    else:
                        raise ValueError("用法：/plugins [info|enable|disable <ID> | reload | doctor]")
                    continue
                if command in ("/plugins", "/tools", "/prompt", "/presets", "/capabilities", "/mcp"):
                    if command == "/mcp":
                        if args not in ([], ["tools"]):
                            raise ValueError("用法：/mcp [tools]")
                        if args:
                            command = "/mcp tools"
                    elif command == "/prompt":
                        if args not in ([], ["sections"], ["stats"], ["show"], ["show", "raw"]):
                            raise ValueError("用法：/prompt [sections|stats|show [raw]]")
                        if args and args != ["sections"]:
                            command = " ".join([command, *args])
                    elif args != (["doctor"] if command == "/plugins" else []):
                        raise ValueError("用法：" + ("/plugins doctor" if command == "/plugins" else command))
                    if command == "/presets":
                        feedback(await run_disk(plugin_view.presets, config))
                    else:
                        view = "doctor" if command == "/plugins" else command
                        current = await active_config()
                        if view == "doctor":
                            issues = list(load_errors)
                            try:
                                issues.extend(await plugin_view.inspect_turn(view, current, extension_runtime, store, session_id))
                            except (ValueError, RuntimeError, OSError) as exc:
                                issues.append(str(exc))
                            issues.extend(format_extension_diagnostic(d) for r in extension_runtime._runtimes()
                                          for d in r.diagnostics if d.kind != "info")
                            feedback(f"最近加载 {load_ms:.2f} ms · " + ("\n".join(dict.fromkeys(issues)) or "未发现插件错误"))
                        else:
                            feedback(await plugin_view.inspect_turn(
                                view, current, extension_runtime, store, session_id,
                                terminal=prompt if rich_terminal else None))
                    continue
                if command == "/effort":
                    current = await active_config()
                    if current.child_profile and args:
                        raise ValueError("子 Agent 沿用创建时的推理强度，不能在续聊中调整。")
                    if args == ["refresh"]:
                        try:
                            levels = await refresh_efforts(current, store, session_id, extension_runtime)
                        except (ValueError, OSError, RuntimeError) as exc:
                            feedback(f"{exc} 原档位和缓存未变。", error=True)
                        else:
                            feedback("已刷新 · " + models.effort(current, [], refreshed=levels))
                        continue
                    feedback(models.effort(current, args))
                    config = models.apply(config)
                    continue
                if command == "/model":
                    if args == ["refresh"]:
                        feedback(await models.refresh(config))
                        config = models.apply(config)
                        continue
                    confirmed = len(args) == 2 and args[1] == "--confirm-history"
                    if len(args) > 1 and not confirmed:
                        raise ValueError("用法：/model [已配置名称 [--confirm-history]]")
                    if not args:
                        current = current_model()
                        active = None
                        if session_id and await run_disk(store.delegated_from, session_id):
                            active = await active_config()
                        feedback(f"当前模型：{current}")
                        for name in config.model_catalog:
                            try:
                                config.require_credentials(name)
                            except ValueError as exc:
                                feedback(f"{name} · {exc}")
                                continue
                            profile = config.model_profiles.get(name)
                            image = "图片已启用" if name in config.image_models else "图片未启用"
                            effort = active.reasoning_effort if active and name == current else profile and profile.reasoning_effort
                            effort = effort or "沿用端点默认"
                            provider = name[1:].partition("/")[0] if name.startswith("@") else ""
                            suffix = f" · {config.providers[provider].protocol}" if config.providers else ""
                            feedback(f"{name} · {image} · 推理级别：{effort}{suffix}")
                    elif session_id:
                        await switch_model(session_id, args[0], config, store=store, confirm_history=confirmed)
                        clear_project_state()
                        status.model = args[0]
                        feedback(f"已选择 {args[0]}。用 /resume 继续未完成轮次。")
                    else:
                        if args[0] not in config.model_catalog:
                            raise ValueError("模型未配置，请用 /model 查看可选名称。")
                        config = replace(config, model=args[0], fallback_models=tuple(dict.fromkeys((config.model, *config.fallback_models))))
                        clear_project_state()
                        status.model = config.model
                        feedback(f"已选择 {args[0]}。")
                    continue
                if command in ("/prompts", "/skills", "/reload"):
                    await resources(command, args)
                    continue
                if command in ("/image", "/paste-image"):
                    if command == "/paste-image" and args:
                        raise ValueError("用法：/paste-image")
                    if command == "/image" and not raw_arg:
                        if not pending_images:
                            feedback("暂无待发送图片。用 /image <路径> 或 /paste-image 附加。")
                        else:
                            for item in pending_images:
                                feedback(f"待发送图片：{item.name} · {item.mime} · {item.size}B")
                            feedback(f"共 {len(pending_images)} 张；随下一次普通消息发送。")
                        continue
                    if command == "/image" and raw_arg == "clear":
                        count = len(pending_images)
                        pending_images.clear()
                        feedback(f"已清空 {count} 张待发送图片。" if count else "暂无待发送图片。")
                        continue
                    if not image_supported():
                        feedback(f"当前模型 {current_model()} 未确认支持图片输入；"
                                 "请设置 AGENT_IMAGE_MODELS、用户模型的 imageInput，或用 /model 切换后再附加。", error=True)
                        continue
                    if len(pending_images) >= MAX_IMAGE_COUNT:
                        raise ValueError(f"一次最多附带 {MAX_IMAGE_COUNT} 张图片。")
                    try:
                        if command == "/paste-image":
                            attachment = await run_disk(load_clipboard_image)
                        else:
                            path = raw_arg
                            if len(path) >= 2 and path[0] == path[-1] and path[0] in "\"'":
                                path = path[1:-1]
                            attachment = await run_disk(load_image, path)
                    except (OSError, ValueError) as exc:
                        feedback(f"图片附加失败：{exc}", error=True)
                        continue
                    pending_images.append(attachment)
                    feedback(f"已附加图片 {attachment.name}（{attachment.mime}，{attachment.size}B）；"
                             f"共 {len(pending_images)} 张，随下一次普通消息发送。")
                    continue
                if command == "/pending":
                    inputs.accept(stripped)
                    continue
                if command == "/take":
                    if len(args) > 1:
                        raise ValueError("用法：/take [steer|follow]")
                    inputs.take(args[0] if len(args) == 1 else None)
                    continue
                if command == "/clear-queue":
                    inputs.steering.clear()
                    inputs.followups.clear()
                    print_chat("排队输入已清空。")
                    continue
                if command in ("/new", "/open", "/fork", "/exit") and (inputs.steering or inputs.followups):
                    inputs.pending()
                    if command != "/exit":
                        raise ValueError("请先用 /take 取回排队输入，或 /clear-queue 清空。")
                if command == "/import":
                    if not raw_arg:
                        raise ValueError("用法：/import <文件路径.jsonl>")
                    secrets = (config.api_key, *Config.export_secrets_from_env())
                    imported = await run_disk(store.import_session, raw_arg, secrets=secrets)
                    print_chat(f"已导入会话 {imported}，使用 /open {imported} 打开已完成会话。", markup=False)
                    display(render_sessions, [store.describe(imported)])
                    continue
                if command == "/share":
                    if args == ["copy"]:
                        if share_preview is None:
                            raise ValueError("请先用 /share 预览当前会话。")
                        await run_disk(copy_text, share_preview)
                        share_preview = None
                        feedback("已将预览文本复制到剪贴板。")
                    elif not args:
                        if session_id is None:
                            raise ValueError("尚未提交任务，请先创建会话。")
                        secrets = (config.api_key, *Config.export_secrets_from_env())
                        html = await run_disk(store.render_export_html, session_id, secrets=secrets)
                        preview = terminal_text(export_text(html))
                        print_chat(preview, markup=False, highlight=False, emoji=False, soft_wrap=True)
                        share_preview = preview
                        feedback("核对上述本地预览后，可输入 /share copy 复制文本。")
                    else:
                        raise ValueError("用法：/share 或 /share copy")
                    continue
                if command in ("/export", "/compact", "/name") and session_id is None:
                    raise ValueError("尚未提交任务，请先创建会话。")
                if command == "/export":
                    if not raw_arg:
                        raise ValueError("用法：/export <路径.html 或 路径.jsonl>")
                    secrets = (config.api_key, *Config.export_secrets_from_env())
                    path = await run_disk(store.export, session_id, raw_arg, secrets=secrets)
                    print_chat(f"已导出 {path}", markup=False)
                    continue
                if command == "/compact":
                    print_chat("正在压缩上下文，Ctrl+C 可中止。")
                    state = await run_interruptibly(compact_session(session_id, config, focus=raw_arg, store=store,
                        extension_runtime=extension_runtime, delegation=True))
                    if state is None:
                        print_chat("已中止压缩。")
                    elif state.summary_error:
                        print_chat(f"压缩未完成：{state.summary_error}", markup=False)
                    else:
                        print_chat(f"压缩已保存，覆盖到历史第 {state.summary_until} 条。", markup=False)
                    continue
                if command == "/name":
                    await run_disk(store.set_name, session_id, raw_arg)
                    print_chat(f"会话名称已更新为 {raw_arg}", markup=False, highlight=False, emoji=False)
                    continue
                expected = 1 if command == "/open" else 0
                with_summary = False
                if command in ("/fork", "/open") and "--summary" in args:
                    if args.count("--summary") != 1:
                        raise ValueError("--summary 只能指定一次。")
                    with_summary = True
                    args.remove("--summary")
                fork_args = command == "/fork" and (len(args) == 1 or (len(args) == 2 and args[0] in ("--message", "--node")))
                history_args = command == "/history" and args in (["--messages"], ["--all"])
                if len(args) != expected and not fork_args and not history_args:
                    if command in ("/fork", "/history"):
                        raise ValueError("用法：" + COMMANDS[command])
                    raise ValueError(f"用法：{command}" + (" <会话 ID|last> [--summary]" if command == "/open" else ""))
                if command == "/exit":
                    commit_pending()
                    return
                if command == "/help":
                    for name, description in visible_commands(config).items():
                        print_chat(f"{name}  {description}", markup=False)
                    for name, extension_command in extension_runtime.commands.items():
                        print_chat(f"/{name}  {extension_command.description}", markup=False)
                elif command == "/session":
                    if session_id is None:
                        print_chat("尚未提交任务。")
                    else:
                        display(render_diagnostics, await run_disk(store.diagnostics, session_id), config=config)
                elif command == "/sessions":
                    workspace = store.workspace(session_id) if session_id is not None else config.workspace
                    display(render_sessions, await run_disk(store.summaries, workspace))
                elif command == "/tree":
                    workspace = store.workspace(session_id) if session_id is not None else config.workspace
                    entries = await run_disk(store.summaries, workspace)
                    display(render_tree, entries, current_session_id=session_id)
                    print_chat("使用 /open <ID> 切换，/history 查看轮次，/fork <轮次> 创建分支。", markup=False)
                elif command in ("/history", "/resume", "/fork") and session_id is None:
                    raise ValueError("尚未提交任务，请先创建会话。")
                elif command == "/history":
                    messages = args == ["--messages"]
                    all_nodes = args == ["--all"]
                    read = store.message_nodes if all_nodes else store.user_history if messages else store.history
                    display(render_history, await run_disk(read, session_id), messages=messages, nodes=all_nodes)
                elif command == "/branch-summary":
                    if session_id is None:
                        raise ValueError("尚未创建会话。")
                    info = await run_disk(store.branch_info, session_id)
                    if info["source"] and not (info["result"] and info["result"]["text"]):
                        print_chat("正在生成分支摘要，Ctrl+C 可中止。")
                        await run_interruptibly(summarize_branch(session_id, config, store=store,
                            extension_runtime=extension_runtime, delegation=True))
                    display(render_branch_info, await run_disk(store.branch_info, session_id))
                elif command == "/new":
                    clear_pending()
                    config = await config_for(None)
                    disabled_here.clear()
                    skills = SkillCache(config)
                    session_id = None
                    await reset_prompt()
                    print_chat("已切换到新会话。")
                elif command == "/resume":
                    resume_current = True
                elif command == "/fork":
                    parent_id = session_id
                    try:
                        selected_message = int(args[1]) if len(args) == 2 and args[0] == "--message" else None
                        selected_node = int(args[1]) if len(args) == 2 and args[0] == "--node" else None
                        turn = int(args[0]) if len(args) == 1 else None
                    except ValueError:
                        raise ValueError("用法：/fork [轮次] 或 /fork --message N 或 /fork --node N，编号须为正整数。") from None
                    child_id = await run_disk(store.fork, parent_id, turn=turn, message=selected_message,
                                              node=selected_node, summary=with_summary)
                    config = await run_disk(resolve_preset, config, child_id)
                    session_id = child_id
                    skills = SkillCache(config)
                    clear_pending()
                    await reset_prompt()
                    print_chat(f"已分叉并切换到会话 {session_id}，来源 {parent_id}", markup=False)
                    if selected_message is not None:
                        print_chat("原文已放回输入区，修改并提交后才运行。分叉不会恢复工作区文件。")
                    if selected_node is not None:
                        print_chat("已定位历史节点；用户节点可编辑原文，其他安全节点请提交新的继续要求。不会恢复文件或重放工具。")
                    if with_summary:
                        print_chat("正在生成源分支后续探索的摘要，Ctrl+C 可中止；新分支已保留。")
                        await run_interruptibly(summarize_branch(session_id, config, store=store,
                            extension_runtime=extension_runtime, delegation=True))
                        display(render_branch_info, await run_disk(store.branch_info, session_id))
                elif command == "/open":
                    selected = args[0]
                    if selected == "last":
                        workspace = store.workspace(session_id) if session_id is not None else config.workspace
                        entries = await run_disk(store.summaries, workspace)
                        if not entries:
                            raise ValueError("当前工作区暂无会话。")
                        selected = entries[0]["session_id"]
                    opened = check_open(store, selected)
                    selected_config = await config_for(selected)
                    if with_summary:
                        if session_id is None:
                            raise ValueError("当前没有可离开的分支；可不带 --summary 打开目标。")
                        if session_id == selected:
                            print_chat("当前已在该分支。")
                            continue
                        print_chat("正在生成离开分支摘要，Ctrl+C 可中止。")
                        item = await run_interruptibly(summarize_branch(
                            selected, selected_config, store=store, leaving=session_id,
                            extension_runtime=extension_runtime, delegation=True,
                        ))
                        if item is None or item["error"]:
                            reason = "已取消" if item is None else item["error"]
                            feedback(f"切换摘要未完成（{reason}），仍在原分支。可重试或不带 --summary 打开目标。", error=True)
                            continue
                        print_chat("已携带离开分支摘要。" if item["text"] else "无需要携带的新增历史。")
                    config = selected_config
                    disabled_here.clear()
                    skills = SkillCache(config)
                    session_id = selected
                    offer_approval = opened.stop_reason == "requires_approval"
                    clear_pending()
                    await reset_prompt()
                    print_chat(f"已打开会话 {session_id}", markup=False)
                if not resume_current:
                    continue

            renderer = StreamRenderer(status.model, verbose_tools=verbose_tools, chat_status=status, ui=ui)

            def observe(event):
                nonlocal session_id, shell_pending, images_pending
                if event.kind == "run_start":
                    session_id = event.session_id
                    if shell_pending:
                        shell_context.clear()
                        shell_pending = False
                    if images_pending:
                        pending_images.clear()
                        images_pending = False
                renderer(event)

            # 只考虑这次前台原文。恢复、模板、附件和排队输入不自动提取。
            raw_user = (message if not resume_current and not stripped.startswith("/")
                        and not pending_images and not shell_context else None)

            async def execute_messages():
                nonlocal message, raw_user, session_id, renderer, resume_current, shell_pending, images_pending
                steering = False
                queue = None
                first = True
                while True:
                    payload = message
                    images = None
                    if first and not resume_current:
                        if pending_images:
                            images = list(pending_images)
                            images_pending = True
                            feedback(f"随本次消息发送 {len(images)} 张图片。")
                        if shell_context and not message.strip().startswith("/"):
                            payload = format_shell_context(shell_context) + message
                            shell_pending = True
                    transcript = getattr(status, "transcript", None)
                    if transcript is not None and not resume_current:
                        transcript.user(message, images=[item.to_record() for item in images] if images else None)
                    if (images and session_id is not None
                            and await run_disk(store.draft_prompt, session_id) is not None):
                        if not inputs.draft:
                            inputs.draft = message
                        raise ValueError("分支原文待编辑时暂不支持附带图片；请先提交原文或 /image clear。")
                    options = dict(store=store, on_event=observe, has_steering=inputs.has_steering,
                                   extension_runtime=extension_runtime, choose_child_approval=child_approval)
                    if resume_current:
                        resume_current = False
                        turn = resume_task(session_id, config, **options)
                    else:
                        options.update(workspace_references=True, images=images)
                        if session_id is None:
                            if startup_workspace is not None and config.model != default_model:
                                options["initial_model"] = config.model
                            turn = run_task(payload, config, **options)
                        else:
                            if queue is not None:
                                options.update(steering=steering, on_user_saved=queue.popleft)
                            turn = submit_turn(session_id, payload, config, **options)
                    try:
                        state = await inputs.run(turn, prompt)
                    except FileReferenceError:
                        if queue is None and not inputs.draft:
                            inputs.draft = message
                        raise
                    if state is None:
                        return None
                    first = False
                    session_id = state.session_id
                    skills.invalidate()
                    status.metrics = await run_disk(store.metrics, session_id)
                    steering = state.stop_reason == "steered"
                    if not steering and not state.finished:
                        return state
                    queue = inputs.steering or (inputs.followups if state.finished else None)
                    if not queue:
                        return state
                    finish_response(renderer, state)
                    renderer = StreamRenderer(status.model, verbose_tools=verbose_tools, chat_status=status, ui=ui)
                    raw_user = None
                    message = queue[0]

            state = await run_interruptibly(execute_messages())
            if state is None:
                renderer.close()
                print_chat("已停止当前任务，返回输入。")
                if session_id is not None and store.pending(session_id) is not None:
                    print_chat("工具可能已执行但结果未落盘。请先核对工作区，输入 /new 开始新任务。")
                elif session_id is not None:
                    print_chat("输入 /new 开始新任务，或退出后用 resume 续跑适用的会话。")
                if inputs.steering or inputs.followups:
                    inputs.pending()
                if inputs.exit_requested:
                    commit_pending()
                    return
                continue
            session_id = state.session_id
            finish_response(renderer, state)
            for command, local_state in project_state.items():
                if (state.finished and state.stop_reason == "done" and not temporary
                        and raw_user is not None and "auto" in local_state):
                    owner = PROJECT_COMMANDS[command][0]
                    if not plugin_configured(config, owner):
                        local_state.clear()
                        continue
                    after_turn = getattr(interface(owner), "after_turn", None)
                    if after_turn is None:
                        continue

                    try:
                        if config.execution_stopped() or await run_disk(store.delegated_from, session_id):
                            local_state.clear()
                        else:
                            notice = await run_interruptibly(after_turn(
                                raw_user, config=await active_config(), store=store, session_id=session_id,
                                temporary=temporary, state=local_state,
                            ))
                            if notice:
                                feedback(mask_known(notice, known_keys(config)))
                            elif notice is None:
                                local_state.clear()
                    except (ValueError, OSError, RuntimeError) as exc:
                        local_state.clear()
                        feedback(mask_known(str(exc), known_keys(config)), error=True)
            if not state.finished:
                offer_approval = state.stop_reason == "requires_approval"
                if state.stop_reason == "no_progress":
                    feedback("检测到重复调用，已停止。请核对工具结果，用 /new 开始新任务并说明已有进展。")
                elif not offer_approval and state.stop_reason != "model_length":
                    feedback("本轮未完成。可用 /new 开始新任务，或退出后用 resume 恢复适用的会话。")
                if inputs.steering or inputs.followups:
                    inputs.pending()
        except (RuntimeError, ValueError, OSError) as exc:
            feedback(str(exc), error=True)
            if message.strip().startswith(("/skill:", PROMPT_PREFIX)) and not (inputs.steering or inputs.followups):
                inputs.draft = message
            if (isinstance(exc, ImageCapabilityError) and not message.strip().startswith("/")
                    and not (inputs.steering or inputs.followups)):
                # 图片能力不足时保留用户刚输入的内容，避免未发送轮次丢失。
                inputs.draft = message
            if inputs.steering or inputs.followups:
                inputs.pending()
