"""从 UI 设置构建输入区按键绑定；无效按键与跨动作同键冲突回退默认并记录诊断。

默认绑定与历史 ``new_prompt`` 内联绑定完全一致，保证默认快捷键不变。
"""

from __future__ import annotations

from prompt_toolkit.filters import Condition

from coding_agent.core.ui_settings import DEFAULT_KEYBINDINGS
from .editor import open_in_editor


def _parse_key(spec: str):
    # 复用 prompt_toolkit 的解析，确保别名（tab/c-i、enter/c-m）得到同一规范键。
    from prompt_toolkit.key_binding.key_bindings import _parse_key as parse

    return parse(spec)


def resolve_bindings(overrides=None, diagnostics=None) -> dict[str, tuple[str, ...]]:
    """返回动作名到最终按键序列，保证没有两个动作抢同一键。

    - 单个动作按键无效时回退该动作默认序列。
    - 跨动作同键（含默认键与别名解析结果）视为冲突：把引入覆盖且与默认不同的
      动作回退到默认序列，重复到无冲突；默认序列之间本身不冲突，因此必然收敛。
    """
    overrides = overrides or {}
    diagnostics = diagnostics if diagnostics is not None else []
    resolved: dict[str, tuple[str, ...]] = {}
    for action, default in DEFAULT_KEYBINDINGS.items():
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
                if override and tuple(override) != tuple(DEFAULT_KEYBINDINGS[action]):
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
                f"已回退默认 {list(DEFAULT_KEYBINDINGS[action])}。"
            )
            resolved[action] = DEFAULT_KEYBINDINGS[action]
    return resolved


def build_keybindings(view, get_prompt, overrides=None, diagnostics=None):
    """返回 (KeyBindings, diagnostics)。

    ``overrides`` 为动作名到按键序列的映射。先经 ``resolve_bindings`` 处理无效
    按键与跨动作同键冲突，再把结果绑定到输入区。``get_prompt`` 延迟取得输入区，
    用于 Ctrl+C 停止与 Esc 取消补全。
    """
    from prompt_toolkit.key_binding import KeyBindings

    diagnostics = diagnostics if diagnostics is not None else []
    resolved = resolve_bindings(overrides, diagnostics)
    keys = KeyBindings()

    def bind(action, handler, *, filter=None):
        for spec in resolved[action]:
            decorator = keys.add(spec, eager=True, **({"filter": filter} if filter is not None else {}))
            decorator(handler)

    def toggle_tool(event):
        view.toggle_tool()

    def scroll_up(event):
        view.offset += max(1, event.app.output.get_size().rows // 2)

    def scroll_down(event):
        view.offset = max(0, view.offset - max(1, event.app.output.get_size().rows // 2))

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

    bind("toggleTool", toggle_tool)
    bind("scrollUp", scroll_up)
    bind("scrollDown", scroll_down)
    bind("submit", submit)
    bind("complete", complete)
    bind("dismiss", dismiss,
         filter=Condition(lambda: get_prompt().default_buffer.complete_state is not None))
    bind("newline", newline)
    bind("interrupt", interrupt)
    bind("externalEditor", external_editor)
    return keys, diagnostics
