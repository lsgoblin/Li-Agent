"""工作区和模型的启动选择，以及欢迎页和对话共用的字标。"""

from collections.abc import Callable
from functools import cache
from pathlib import Path

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.completion import PathCompleter
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, Dimension, DynamicContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.containers import Float, FloatContainer, HorizontalAlign, WindowAlign
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame, TextArea
from rich.text import Text

from coding_agent.host.config import Config
from coding_agent.host.disk import run_disk
from coding_agent.host.session.export import redact


GLYPHS = {
    "L": ("#    ", "#    ", "#    ", "#    ", "#####"),
    "I": ("#####", "  #  ", "  #  ", "  #  ", "#####"),
    "-": ("     ", "     ", "#####", "     ", "     "),
    "A": (" ### ", "#   #", "#####", "#   #", "#   #"),
    "G": (" ####", "#    ", "# ###", "#   #", " ####"),
    "E": ("#####", "#    ", "#### ", "#    ", "#####"),
    "N": ("#   #", "##  #", "# # #", "#  ##", "#   #"),
    "T": ("#####", "  #  ", "  #  ", "  #  ", "  #  "),
}
LOGO = "LI-AGENT"
FACE_COLORS = ("#899fff", "#91aaff", "#9cbaff", "#a3c6fc", "#a7d3f9", "#a8dff2", "#a9eae7", "#a9f2d9")
DEPTH_LAYERS = (("#394e78", "▒"), ("#607db0", "▓"))
GLYPH_GAP = 2
LOGO_SCALES = (
    ((2, 2, 2, 2, 2), 2),
    ((2, 1, 1, 1, 2), 2),
    ((1, 1, 1, 1, 1), 1),
)
STYLE = Style.from_dict({
    "welcome frame.border": "dim",
    "welcome.label": "bold",
    "welcome.hint": "dim",
    "welcome.error": "ansired bold",
    "welcome.active": "bold underline",
})


@cache
def _logo_fragments(column_widths: tuple[int, ...], row_height: int):
    glyph_width = sum(column_widths)
    depth = len(DEPTH_LAYERS)
    width = (glyph_width + GLYPH_GAP) * len(LOGO) - GLYPH_GAP + depth
    height = len(GLYPHS["L"]) * row_height + depth
    canvas = [[("", " ")] * width for _ in range(height)]
    for position, (letter, color) in enumerate(zip(LOGO, FACE_COLORS, strict=True)):
        left = position * (glyph_width + GLYPH_GAP)
        expanded_rows = [
            "".join(cell * size for cell, size in zip(line, column_widths, strict=True))
            for line in GLYPHS[letter]
        ]
        glyph = [line for line in expanded_rows for _ in range(row_height)]
        # 从后向前绘制，让字标正面盖住向右下延伸的侧面。
        for layer, fragment in enumerate((*DEPTH_LAYERS, (color, "█"))):
            offset = depth - layer
            for row, line in enumerate(glyph):
                for column, cell in enumerate(line):
                    if cell == "#":
                        canvas[row + offset][left + column + offset] = fragment

    fragments = []
    for row, cells in enumerate(canvas):
        if row:
            fragments.append(("", "\n"))
        fragments.extend(cells)
    return width, height, fragments


def _visible_logo(width: int, rows: int):
    for scale in LOGO_SCALES:
        columns, height, fragments = _logo_fragments(*scale)
        if columns <= width and height + 8 <= rows:
            return height, fragments
    return 1, [("#a9eae7 bold", "Li-Agent")]


def chat_banner(columns: int, rows: int) -> Text:
    _, fragments = _visible_logo(max(1, columns - 4), rows)
    return Text.assemble(*((text, style) for style, text in fragments))


def _logo_window(width: Callable[[], int]) -> Window:
    def visible_logo():
        return _visible_logo(width(), get_app().output.get_size().rows)

    return Window(
        FormattedTextControl(lambda: visible_logo()[1]),
        height=lambda: visible_logo()[0],
        align=WindowAlign.CENTER,
        wrap_lines=False,
    )


async def choose_start(
    config: Config, configure_workspace: Callable[[str], Config],
) -> tuple[Config, str] | None:
    models = config.model_catalog
    model_index = 0
    error = ""
    checking = False
    editor = TextArea(
        text=str(Path(config.workspace).absolute()),
        height=1, multiline=False, wrap_lines=False, complete_while_typing=False,
        completer=PathCompleter(only_directories=True, expanduser=True),
    )
    editor.buffer.cursor_position = len(editor.text)

    def model_fragments():
        model = "".join(char if char.isprintable() else " " for char in models[model_index])
        position = f"   {model_index + 1}/{len(models)}" if len(models) > 1 else ""
        return [("class:welcome.label", " 模型    "), ("", model), ("class:welcome.hint", position)]

    model_control = FormattedTextControl(model_fragments, focusable=True, show_cursor=False)
    model_window = Window(
        model_control, height=1, wrap_lines=False,
        style=lambda: "class:welcome.active" if has_focus(model_control)() else "",
    )

    def status_fragments():
        if error:
            return [("class:welcome.error", error)]
        if checking:
            hint = "正在打开工作区…"
        elif panel_width() >= 68:
            hint = "Ctrl+Space 补全目录  ·  Tab 切换  ·  ↑↓ 选模型  ·  Enter 进入对话"
        else:
            hint = "Tab 切换  ·  ↑↓ 选择  ·  Enter 确认"
        return [("class:welcome.hint", hint)]

    def panel_width():
        return max(1, min(100, get_app().output.get_size().columns - 4))

    def rows():
        return get_app().output.get_size().rows

    workspace_label = Window(
        FormattedTextControl([("class:welcome.label", " 工作区  ")]),
        width=lambda: min(9, max(0, panel_width() - 5)), height=1, wrap_lines=False,
    )
    fields = HSplit([VSplit([workspace_label, editor]), model_window])
    framed = Frame(fields)
    panel = HSplit([
        ConditionalContainer(_logo_window(panel_width), Condition(lambda: rows() >= 5)),
        ConditionalContainer(Window(height=1), Condition(lambda: rows() >= 8)),
        DynamicContainer(lambda: framed if rows() >= 7 and panel_width() >= 16 else fields),
        ConditionalContainer(
            Window(FormattedTextControl(status_fragments), height=1, wrap_lines=False),
            Condition(lambda: rows() >= 3),
        ),
    ], width=lambda: Dimension.exact(panel_width()))
    layout = Layout(FloatContainer(
        HSplit([
            Window(height=Dimension(weight=2)),
            VSplit([panel], align=HorizontalAlign.CENTER),
            Window(height=Dimension(weight=3)),
        ], style="class:welcome"),
        [Float(
            xcursor=True, ycursor=True, attach_to_window=editor.window,
            content=CompletionsMenu(max_height=6, scroll_offset=1),
        )],
    ), focused_element=editor)

    keys = KeyBindings()

    @keys.add("tab")
    @keys.add("s-tab")
    def change_field(event):
        editor.buffer.cancel_completion()
        event.app.layout.focus(editor if has_focus(model_control)() else model_control)

    @keys.add("up", filter=has_focus(model_control))
    @keys.add("left", filter=has_focus(model_control))
    def previous_model(event):
        nonlocal model_index, error
        model_index = (model_index - 1) % len(models)
        error = ""

    @keys.add("down", filter=has_focus(model_control))
    @keys.add("right", filter=has_focus(model_control))
    def next_model(event):
        nonlocal model_index, error
        model_index = (model_index + 1) % len(models)
        error = ""

    @keys.add("c-space", filter=has_focus(editor.buffer))
    def complete_path(event):
        editor.buffer.start_completion(select_first=False)

    @keys.add("enter", eager=True)
    def confirm(event):
        nonlocal checking, error
        if checking:
            return
        state = editor.buffer.complete_state
        if state and state.completions:
            editor.buffer.apply_completion(state.current_completion or state.completions[0])
            return
        path_text = editor.text
        model = models[model_index]
        checking, error = True, ""

        def load():
            path = Path(path_text).expanduser().resolve()
            if not path_text.strip() or not path.is_dir():
                raise ValueError("工作区不存在或不是目录，请输入有效路径。")
            return configure_workspace(str(path))

        async def apply():
            nonlocal checking, error, models, model_index
            try:
                selected = await run_disk(load)
                if model not in selected.model_catalog:
                    models, model_index = selected.model_catalog, 0
                    raise ValueError("模型配置已更新，请重新选择模型。")
                selected.require_credentials(model)
            except (OSError, RuntimeError, ValueError) as exc:
                message = redact(str(exc), (config.api_key, *Config.export_secrets_from_env()))
                error = "".join(char if char.isprintable() else " " for char in message)
            else:
                event.app.exit(result=(selected, model))
            finally:
                checking = False
                event.app.invalidate()

        event.app.create_background_task(apply())

    @keys.add("c-c", eager=True)
    @keys.add("c-d", filter=has_focus(model_control))
    def exit_setup(event):
        event.app.exit(result=None)

    app = Application(layout=layout, key_bindings=keys, style=STYLE, full_screen=True)
    try:
        return await app.run_async()
    except (KeyboardInterrupt, EOFError):
        return None
