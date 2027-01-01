"""在终端聊天中展示请求并读取一次键盘决定。"""

from collections.abc import Callable
from functools import lru_cache

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.data_structures import Point
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from rich.text import Text

from coding_agent.host.console.render import console


async def choose_approval(details: str, status: Callable[[int], str], *, child: bool = False) -> str:
    kind = "MCP" if details.startswith("MCP 调用") else "Bash"
    selected = None
    top = 0
    keys = KeyBindings()

    @lru_cache(maxsize=1)
    def wrapped_details(width):
        return [line.plain for line in Text(details).wrap(console, width, overflow="fold")]

    def width():
        return max(1, get_app().output.get_size().columns)

    def options():
        return [
            ("reverse bold" if selected == "approve" else "", "› 允许（仅本次）" if selected == "approve" else "  允许（仅本次）"),
            ("", "\n"),
            ("reverse bold" if selected == "reject" else "", "› 拒绝" if selected == "reject" else "  拒绝"),
        ]

    @keys.add("up")
    def select_allow(event):
        nonlocal selected
        selected = "approve"

    @keys.add("down")
    def select_reject(event):
        nonlocal selected
        selected = "reject"

    @keys.add("enter")
    def submit(event):
        if selected is not None:
            event.app.exit(result=selected)

    @keys.add("escape")
    def reject(event):
        nonlocal selected
        selected = "reject"
        event.app.exit(result=selected)

    @keys.add("c-c")
    @keys.add("c-d")
    def exit_chat(event):
        event.app.exit(exception=EOFError())

    if child:
        @keys.add("c-x")
        def stop_child(event):
            event.app.exit(result="stop_child")

    pane = Window(FormattedTextControl(lambda: "\n".join(wrapped_details(width())),
                                       get_cursor_position=lambda: Point(x=0, y=min(top, len(wrapped_details(width())) - 1))),
                  get_vertical_scroll=lambda window: top, dont_extend_height=True, wrap_lines=False)

    @keys.add("pageup")
    @keys.add("pagedown")
    def turn_page(event):
        nonlocal top
        if pane.render_info is None:
            return
        height = pane.render_info.window_height
        last_page = max(0, pane.render_info.content_height - height)
        direction = -1 if event.key_sequence[0].key == "pageup" else 1
        top = max(0, min(last_page, pane.vertical_scroll + direction * height))

    def hint():
        text = "↑/↓ 选择 · Enter 确认 · Esc 拒绝"
        if child:
            text += " · Ctrl+X 只停子任务 · Ctrl+C 停止任务"
        else:
            text += " · Ctrl+C 暂停退出"
        if pane.render_info is not None and pane.render_info.content_height > pane.render_info.window_height:
            text += " · PgUp/PgDn 查看详情"
        return text

    menu = Window(FormattedTextControl(options, focusable=True), height=2, always_hide_cursor=True)
    panel = HSplit([
        Window(FormattedTextControl([("bold", f"─ 等待审批 · {kind} ─")]), height=1),
        pane,
        menu,
        Window(FormattedTextControl(hint), height=1),
        ConditionalContainer(Window(FormattedTextControl(lambda: status(width())),
                                    height=2, style="reverse"),
                             Condition(lambda: get_app().output.get_size().rows >= 9)),
    ])
    return await Application(layout=Layout(panel, focused_element=menu), key_bindings=keys, full_screen=False).run_async(
        handle_sigint=not child)
