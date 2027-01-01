"""从 UI 设置构建输入区按键绑定；无效按键与跨动作同键冲突回退默认并记录诊断。

默认绑定与历史 ``new_prompt`` 内联绑定完全一致，保证默认快捷键不变。
"""

from __future__ import annotations

from prompt_toolkit.filters import Condition

from coding_agent.host.ui_settings import DEFAULT_KEYBINDINGS
from coding_agent.plugins.entry.editor import open_in_editor


FUNCTION_KEYS = tuple(f"f{i}" for i in range(1, 13))
_SIDEBAR_ACTIONS = {"toggle": ("f2",), "toggle_context": ("f3",), "cycle_focus": ("f6",)}


def _parse_key(spec: str):
    # 复用 prompt_toolkit 的解析，确保别名（tab/c-i、enter/c-m）得到同一规范键。
    from prompt_toolkit.key_binding.key_bindings import _parse_key as parse

    return parse(spec)


def resolve_bindings(overrides=None, diagnostics=None, *, full_screen=False) -> dict[str, tuple[str, ...]]:
    """返回动作名到最终按键序列，保证没有两个动作抢同一键。

    - 单个动作按键无效时回退该动作默认序列。
    - 跨动作同键（含默认键与别名解析结果）视为冲突：把引入覆盖且与默认不同的
      动作回退到默认序列，重复到无冲突；默认序列之间本身不冲突，因此必然收敛。
    """
    overrides = overrides or {}
    diagnostics = diagnostics if diagnostics is not None else []
    defaults = DEFAULT_KEYBINDINGS
    if full_screen:
        defaults = {action: specs for action, specs in defaults.items() if action != "historyView"}
        defaults.update(_SIDEBAR_ACTIONS)
    resolved: dict[str, tuple[str, ...]] = {}
    for action, default in defaults.items():
        specs = overrides.get(action) or default
        try:
            for spec in specs:
                _parse_key(spec)
        except (ValueError, TypeError):
            diagnostics.append(
                f"快捷键 {action}={list(specs)} 无效，已回退默认 {list(default)}。"
            )
            resolved[action] = default
        else:
            resolved[action] = tuple(specs)

    while True:
        owners: dict[object, set[str]] = {}
        for action, specs in resolved.items():
            for spec in specs:
                owners.setdefault(_parse_key(spec), set()).add(action)
        conflicts = {key: actions for key, actions in owners.items() if len(actions) > 1}
        if not conflicts:
            break
        revert = set()
        for actions in conflicts.values():
            for action in actions:
                override = overrides.get(action)
                if override and tuple(override) != defaults[action]:
                    revert.add(action)
        if not revert:
            # 默认序列本身冲突（设计上不应出现）；保留默认并明确告警，不静默覆盖。
            for key, actions in conflicts.items():
                diagnostics.append(
                    f"快捷键冲突：{key!r} 同时用于 {'、'.join(sorted(actions))}；保留默认绑定。"
                )
            break
        for action in sorted(revert):
            diagnostics.append(
                f"快捷键冲突：{action}={list(resolved[action])} 与其他动作同键，"
                f"已回退默认 {list(defaults[action])}。"
            )
            resolved[action] = defaults[action]
    return resolved


def build_keybindings(view, get_prompt, overrides=None, diagnostics=None):
    """返回 (KeyBindings, diagnostics)。

    ``overrides`` 为动作名到按键序列的映射。先经 ``resolve_bindings`` 处理无效
    按键与跨动作同键冲突，再把结果绑定到输入区。``get_prompt`` 延迟取得输入区，
    用于 Ctrl+C 停止与 Esc 取消补全。
    """
    from prompt_toolkit.key_binding import KeyBindings

    diagnostics = diagnostics if diagnostics is not None else []
    resolved = resolve_bindings(overrides, diagnostics, full_screen=view.full_screen)
    if not view.full_screen:
        view.history_key = "/".join(key.upper() for key in resolved["historyView"])
    view.review_key = "/".join(key.upper() for key in resolved["reviewDiff"])
    keys = KeyBindings()
    reviewing = Condition(lambda: view.review_index is not None)
    in_sidebar = Condition(lambda: view.full_screen and get_prompt()._sidebar.focused)
    in_transcript = Condition(lambda: get_prompt().app.layout.current_control is get_prompt()._transcript_control)
    editing = ~reviewing & ~in_sidebar & ~in_transcript

    def bind(action, handler, *, filter=~reviewing):
        for spec in resolved[action]:
            keys.add(spec, eager=True, filter=filter)(handler)

    def toggle_tool(event):
        view.toggle_tool()

    def scroll_up(event):
        page(event, -1)

    def scroll_down(event):
        page(event, 1)

    def page(event, direction):
        if in_sidebar():
            sidebar = get_prompt()._sidebar
            sidebar.scroll(direction * max(1, sidebar.body_height - 1))
        else:
            view.scroll(direction * max(1, event.app.output.get_size().rows // 2))

    def submit(event):
        buffer = event.current_buffer
        state = buffer.complete_state
        if state and state.completions:
            buffer.apply_completion(state.current_completion or state.completions[0])
        else:
            buffer.validate_and_handle()

    def complete(event):
        buffer = event.current_buffer
        state = buffer.complete_state
        if state and state.completions:
            buffer.apply_completion(state.current_completion or state.completions[0])
        else:
            buffer.start_completion(select_first=False)

    def dismiss(event):
        event.current_buffer.cancel_completion()

    def newline(event):
        event.current_buffer.insert_text("\n")

    def interrupt(event):
        stop = getattr(get_prompt(), "_stop_running", None)
        if stop is not None:
            stop()
        else:
            event.app.exit(exception=KeyboardInterrupt)

    def external_editor(event):
        prompt = get_prompt()
        view = getattr(prompt, "_transcript", None)

        def notify(text):
            if view is not None:
                view.notice(text)
            else:
                print(text)

        event.app.create_background_task(open_in_editor(event.current_buffer, notify))

    def leave_review(event):
        view.end_review()
        if not view.show_history:
            event.app.layout.focus(get_prompt().default_buffer)

    def toggle_history(event):
        prompt = get_prompt()
        view.toggle_history()
        prompt.default_buffer.cancel_completion()
        event.app.layout.focus(prompt._transcript_control if view.show_history else prompt.default_buffer)

    def review_diff(event):
        if view.select_diff():
            prompt = get_prompt()
            if view.full_screen:
                prompt._sidebar.review_in_chat()
            prompt.default_buffer.cancel_completion()
            event.app.layout.focus(prompt._transcript_control)

    bind("toggleTool", toggle_tool)
    bind("scrollUp", scroll_up)
    bind("scrollDown", scroll_down)
    bind("submit", submit, filter=editing)
    bind("complete", complete, filter=editing)
    bind("dismiss", dismiss,
         filter=editing & Condition(lambda: get_prompt().default_buffer.complete_state is not None))
    bind("newline", newline, filter=editing)
    bind("interrupt", interrupt, filter=True)
    bind("externalEditor", external_editor, filter=editing)
    bind("reviewDiff", review_diff, filter=~reviewing & Condition(view.has_edit_diff))

    for key, direction in (("up", -1), ("down", 1)):
        def scroll_chat(event, lines=direction):
            view.scroll(lines)
        keys.add(key, filter=~reviewing & in_transcript, eager=True)(scroll_chat)

    if not view.full_screen:
        bind("historyView", toggle_history)
        keys.add("escape", filter=~reviewing & Condition(lambda: view.show_history), eager=True)(toggle_history)

    @keys.add("enter", filter=reviewing, eager=True)
    def toggle_focused_diff(event):
        view.toggle_diff()

    @keys.add("tab", filter=reviewing, eager=True)
    def next_diff(event):
        view.select_diff(1)

    @keys.add("s-tab", filter=reviewing, eager=True)
    def previous_diff(event):
        view.select_diff(-1)

    keys.add("escape", filter=reviewing, eager=True)(leave_review)

    def bind_diff_motion(key, **displacement):
        @keys.add(key, filter=reviewing, eager=True)
        def move(event):
            view.move_diff(**displacement)

    for key, displacement in (
        ("up", {"lines": -1}), ("down", {"lines": 1}),
        ("pageup", {"pages": -1}), ("pagedown", {"pages": 1}),
        ("left", {"columns": -4}), ("right", {"columns": 4}),
    ):
        bind_diff_motion(key, **displacement)

    if view.full_screen:
        def sidebar_action(method, *args):
            def act(event):
                getattr(get_prompt()._sidebar, method)(*args)
            return act

        for method in _SIDEBAR_ACTIONS:
            bind(method, sidebar_action(method))
        keys.add("escape", filter=~reviewing & in_sidebar, eager=True)(sidebar_action("leave_body"))
        keys.add("escape", filter=~reviewing & in_transcript, eager=True)(sidebar_action("focus_chat"))
        for key, direction in (("up", -1), ("down", 1)):
            keys.add(key, filter=~reviewing & in_sidebar, eager=True)(sidebar_action("scroll", direction))

        @keys.add("left", filter=~reviewing & in_sidebar, eager=True)
        @keys.add("right", filter=~reviewing & in_sidebar, eager=True)
        def switch_tab(event):
            sidebar = get_prompt()._sidebar
            if not sidebar.show_context:
                sidebar.select_tab("tools" if sidebar.tab == "session" else "session")

    return keys, diagnostics
