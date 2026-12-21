"""全屏 chat 的侧栏、独立视口和分栏鼠标交互。"""

from prompt_toolkit.filters import Condition
from prompt_toolkit.layout import ConditionalContainer, HSplit, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from rich.console import Console
from rich.text import Text

from .transcript import safe_text


_CONTEXT_LABELS = {
    "system": "系统提示", "rules": "用户与项目规则", "skills": "Skills 目录",
    "tools": "工具定义", "conversation": "历史对话", "tool_traffic": "工具调用与结果",
    "summaries": "历史与分支摘要", "images": "图片附件", "overhead": "请求封装",
}
_wrap_console = Console()


def on_click(action):
    def handle(event):
        if event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT:
            action()
            return None
        return NotImplemented
    return handle


def viewport_mouse(event, focus, scroll):
    if event.event_type == MouseEventType.SCROLL_UP:
        scroll(-3)
    elif event.event_type == MouseEventType.SCROLL_DOWN:
        scroll(3)
    elif event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT:
        focus()
    else:
        return NotImplemented
    return None


class SplitPane(VSplit):
    """拖动开始后在整个分栏区域接收移动和释放事件。"""

    def __init__(self, children, sidebar):
        super().__init__(children)
        self.sidebar = sidebar
        self.dragging = False

    def write_to_screen(self, screen, mouse_handlers, position, parent_style, erase_bg, z_index):
        super().write_to_screen(screen, mouse_handlers, position, parent_style, erase_bg, z_index)
        if not self.sidebar.split:
            self.dragging = False
            return

        left, top = position.xpos, position.ypos
        right, bottom = left + position.width, top + position.height
        divider = right - self.sidebar.width - 1
        original = {y: mouse_handlers.mouse_handlers[y].copy() for y in range(top, bottom)}

        def handle(event):
            x, y = event.position
            if self.dragging and event.event_type in (MouseEventType.MOUSE_MOVE, MouseEventType.MOUSE_UP):
                self.sidebar.resize(right - x - 1)
                self.dragging = event.event_type == MouseEventType.MOUSE_MOVE
                return None
            if (x == divider and event.event_type == MouseEventType.MOUSE_DOWN
                    and event.button == MouseButton.LEFT):
                self.dragging = True
                return None
            return original[y][x](event)

        mouse_handlers.set_mouse_handler_for_range(left, right, top, bottom, handle)


class SidebarBody(UIControl):
    def __init__(self, sidebar):
        self.sidebar = sidebar

    def is_focusable(self):
        return True

    def create_content(self, width, height):
        sidebar = self.sidebar
        tab = sidebar.active_tab
        lines = []
        for row in sidebar.rows():
            for line in safe_text(row).split("\n"):
                wrapped = Text(line, tab_size=4).wrap(_wrap_console, max(1, width - 2), overflow="fold")
                lines.extend(part.plain for part in wrapped)
        sidebar.body_height = height
        start = min(sidebar.offsets[tab], max(0, len(lines) - height))
        sidebar.offsets[tab] = start
        visible = lines[start:start + height]
        return UIContent(get_line=lambda index: [("", " " + visible[index])],
                         line_count=len(visible), show_cursor=False)

    def mouse_handler(self, event):
        return viewport_mouse(event, self.sidebar.focus_body, self.sidebar.scroll)


class ChatSidebar:
    MIN_WIDTH = 80
    MIN_CHAT = 43
    MIN_SIDEBAR = 29

    def __init__(self, prompt, conversation, transcript_control):
        self.app = prompt.app
        self.editor = prompt.default_buffer
        self.conversation = conversation
        self.transcript = prompt._transcript
        self.transcript_control = transcript_control
        self.status = None
        self.wide_open = True
        self.narrow_open = False
        self.preferred_width = 34
        self.tab = "session"
        self.show_context = False
        self.offsets = {"session": 0, "tools": 0, "context": 0}
        self.body_height = 1
        self.body = SidebarBody(self)
        side = HSplit([
            Window(FormattedTextControl(self.tabs), height=1),
            Window(self.body, wrap_lines=False, height=Dimension(min=1, preferred=1)),
            Window(FormattedTextControl(self.metrics), height=self.metrics_height, style="reverse"),
        ], width=lambda: Dimension.exact(self.width) if self.split else Dimension())
        split = SplitPane([
            ConditionalContainer(conversation, Condition(lambda: self.chat_visible)),
            ConditionalContainer(Window(width=1, char="│", style="dim"), Condition(lambda: self.split)),
            ConditionalContainer(side, Condition(lambda: self.visible)),
        ], self)
        root = HSplit([
            Window(FormattedTextControl(self.header), height=1, style="reverse"),
            split,
        ])
        self.app.layout.container = root
        self.app.full_screen = self.app.renderer.full_screen = True
        self.app.before_render += self.repair_focus

    @property
    def wide(self):
        return self.app.output.get_size().columns >= self.MIN_WIDTH

    @property
    def split(self):
        return self.wide and self.wide_open

    @property
    def visible(self):
        return self.split if self.wide else self.narrow_open

    @property
    def chat_visible(self):
        return self.wide or not self.narrow_open

    @property
    def width(self):
        return self.clamp_width(self.preferred_width)

    @property
    def chat_width(self):
        columns = self.app.output.get_size().columns
        return columns - self.width - 1 if self.split else columns

    @property
    def active_tab(self):
        return "context" if self.show_context else self.tab

    @property
    def focused(self):
        return self.app.layout.current_control is self.body

    def clamp_width(self, width):
        columns = self.app.output.get_size().columns
        return max(self.MIN_SIDEBAR, min(width, columns - self.MIN_CHAT - 1))

    def resize(self, width):
        self.preferred_width = self.clamp_width(width)

    def focus_body(self):
        if self.visible:
            if self.transcript.review_index is not None:
                self.transcript.end_review()
            self.app.layout.focus(self.body)

    def focus_chat(self):
        self.app.layout.focus(self.editor)

    def review_in_chat(self):
        if not self.wide:
            self.narrow_open = False

    def repair_focus(self, app):
        if not self.chat_visible:
            self.focus_body()
        elif self.focused and not self.visible:
            self.focus_chat()

    def cycle_focus(self):
        if not self.wide and self.narrow_open:
            self.narrow_open = False
            self.focus_chat()
        elif self.focused:
            self.focus_chat()
        elif self.app.layout.current_control is self.transcript_control:
            if self.visible:
                self.focus_body()
            elif not self.wide:
                self.narrow_open = True
                self.focus_body()
            else:
                self.focus_chat()
        else:
            self.app.layout.focus(self.transcript_control)

    def toggle(self):
        if self.wide:
            self.wide_open = not self.wide_open
        else:
            self.narrow_open = not self.narrow_open
        if self.visible:
            self.focus_body()
        else:
            self.focus_chat()

    def select_tab(self, tab):
        self.tab = tab
        self.show_context = False
        self.focus_body()

    def toggle_context(self):
        if self.show_context and self.visible:
            self.show_context = False
        else:
            if self.wide:
                self.wide_open = True
            else:
                self.narrow_open = True
            self.show_context = True
        self.focus_body()

    def leave_body(self):
        if self.show_context:
            self.toggle_context()
        else:
            self.narrow_open = False
            self.focus_chat()

    def scroll(self, lines):
        tab = self.active_tab
        self.offsets[tab] = max(0, self.offsets[tab] + lines)

    def header(self):
        button = " F2 收起侧栏 " if self.visible else " F2 打开侧栏 "
        focus = ("侧栏" if self.focused else
                 "历史" if self.app.layout.current_control is self.transcript_control else "输入")
        return [("bold", " Li-Agent "),
                ("underline", button, on_click(self.toggle)),
                ("", f" F6 焦点 {focus} ")]

    def tabs(self):
        if self.show_context:
            return [("underline", " ‹ 返回 ", on_click(self.toggle_context)), ("bold", " 上下文构成")]
        return [
            ("bold" if self.tab == tab else "underline", f" {label} ", on_click(lambda tab=tab: self.select_tab(tab)))
            for tab, label in (("session", "会话信息"), ("tools", "工具时间线"))
        ]

    def rows(self):
        status = self.status
        if self.show_context:
            request = status.request if status else None
            counts = request.get("context_breakdown") if request else None
            if counts is None:
                yield "暂无上下文组成记录"
                return
            yield f"第 {request['step']} 步 · 输入占用估算"
            yield ""
            if request.get("context_trace", {}).get("sections_matched") is False:
                yield "系统提示已变化，无法逐段归因"
            for category, label in _CONTEXT_LABELS.items():
                if counts[category]:
                    yield f"{label}  {counts[category]:,}"
            yield ""
            yield f"估算合计  {request['input_estimate']:,}"
        elif self.tab == "tools":
            yield from self.transcript.tool_timeline()
        elif status:
            yield f"状态  {status.phase}"
            yield f"会话  {status.session}"
            yield f"模型  {status.model}"
            yield f"工作区  {status.workspace}"
            if getattr(status, "config", None):
                yield from status.config.permission_summary(status.project_only).split(" · ")

    def metrics_height(self):
        rows = self.app.output.get_size().rows
        return 5 if rows >= 14 else 4 if rows >= 9 else 3

    def metrics(self):
        request = self.status.request if self.status else None
        usage = self.status.request_usage if self.status else None
        read = usage["cache_read_tokens"] if usage else None
        tokens = usage["prompt_tokens"] if usage else 0
        estimate = request["input_estimate"] if request else None
        budget = request["input_budget"] if request else None
        cache_rate = f"{read / tokens:.1%}" if read is not None and tokens else "—"
        context_rate = f"{estimate / budget:.1%}" if estimate is not None else "—"
        details = on_click(self.toggle_context)
        rows = [("bold", " 最近一次请求 "),
                ("underline", "F3 返回" if self.show_context else "F3 明细", details),
                ("", f"\n 缓存命中率  {cache_rate}")]
        height = self.metrics_height()
        if height == 5:
            rows.append(("", f"\n {read:,} / {tokens:,} 输入 token" if read is not None else "\n 缓存用量暂无"))
        rows.extend([("", "\n"), ("underline", " 上下文估算 ", details), ("", context_rate)])
        if height >= 4:
            rows.append(("", f"\n {estimate:,} / {budget:,} 输入预算" if estimate is not None else "\n 输入预算暂无"))
        return rows
