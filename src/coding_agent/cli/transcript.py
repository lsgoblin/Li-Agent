"""纯展示状态：Rich 消息块与 prompt_toolkit 共用，不参与执行或持久化。"""
from io import StringIO

from prompt_toolkit.formatted_text import ANSI
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text

from coding_agent.core.ui_settings import DEFAULT_UI


def safe_text(text):
    return "".join(c if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) < 160)
                   else ascii(c)[1:-1] for c in text)


class Transcript:
    def __init__(self, *, verbose=False, interactive=False, ui=None):
        self.blocks = []
        self.committed = 0
        self.verbose = verbose
        self.interactive = interactive
        self.ui = ui or DEFAULT_UI
        self.theme = self.ui.theme
        self.display = self.ui.display
        self.offset = 0
        self._recent_tool = None
        self._show_recent_tool = False
        self.version = 0
        self._cache = None

    def visible_blocks(self):
        """已提交给终端滚动区的块不再参与布局内渲染。"""
        return self.blocks[self.committed:]

    def has_visible_content(self):
        return self.committed < len(self.blocks) or self._show_recent_tool

    def _latest_pending_tool(self):
        return next((block for block in reversed(self.visible_blocks()) if block["kind"] == "tool"), None)

    def commit(self, *, keep_recent_tool=False):
        """把当前全部块标记为已提交；调用方负责先打印它们。"""
        self._recent_tool = self._latest_pending_tool() if keep_recent_tool else None
        if self.committed == len(self.blocks) and not self._show_recent_tool:
            return
        self._show_recent_tool = False
        self.committed = len(self.blocks)
        self.version += 1
        self.offset = 0
        self._cache = None

    def notice(self, text):
        self.blocks.append({"kind": "notice", "text": text})
        self.version += 1

    def user(self, text, images=None):
        suffix = ""
        if images:
            from coding_agent.core.images import display_marker
            suffix = "\n" + display_marker(images)
        self.blocks.append({"kind": "user", "text": f"你 > {text}{suffix}"})
        self.version += 1
        self.offset = 0

    def delta(self, kind, text, message_index):
        if not self.blocks or self.blocks[-1].get("key") != (kind, message_index):
            self.blocks.append({"kind": kind, "key": (kind, message_index), "text": ""})
        self.blocks[-1]["text"] += text
        self.version += 1
        self.offset = 0

    def tool(self, data, *, ended=False):
        key = data.get("display_id", data["tool_call_id"])
        block = next((b for b in reversed(self.blocks) if b.get("id") == key), None)
        if block is None:
            block = {"kind": "tool", "id": key, "name": data["tool_name"],
                     "arguments": data.get("arguments", ""), "expanded": self.verbose}
            self.blocks.append(block)
        block.update(status="跳过" if data.get("skipped") else "运行中")
        if data.get("result") is not None:
            block["meta"] = dict(data["result"].meta)
        if not ended and data.get("result") is not None:
            block.update(text=data["result"].content, elapsed=data.get("elapsed", 0))
        if ended:
            result = data.get("result")
            block.update(status=("中止·结果未确认" if result is None else
                "跳过" if data.get("skipped") else "待审批·未执行" if result.meta.get("requires_approval") else
                "超时" if result.meta.get("timed_out") else
                "完成" if result.ok else "失败"),
                text=result.to_message() if result is not None else block.get("text", "") + "\n请核对会话状态，禁止自动重放。",
                elapsed=data.get("elapsed", 0))
        self.version += 1
        self.offset = 0

    def toggle_tool(self):
        block = self._latest_pending_tool()
        if block is None:
            block = self._recent_tool
            if block is None:
                return
            self._show_recent_tool = True
        block["expanded"] = not block["expanded"]
        self.version += 1
        self.offset = 0

    def renderable(self, width, *, include_recent_tool=False):
        from .render import tool_preview
        parts = []
        blocks = self.visible_blocks()
        if include_recent_tool and self._show_recent_tool:
            blocks.insert(0, self._recent_tool)
        for b in blocks:
            kind = b["kind"]
            if kind == "user":
                parts.append(Padding(Text(safe_text(b["text"]), style=self.theme.user_style), (1, 0)))
            elif kind == "text_delta":
                parts.append(Padding(Markdown(safe_text(b["text"]), code_theme=self.theme.code_theme), (1, 0)))
            elif kind == "reasoning_delta":
                if not self.display.show_reasoning:
                    continue
                parts.append(Padding(Text("thinking\n" + safe_text(b["text"]), style=self.theme.reasoning_style), (1, 1)))
            elif kind == "tool":
                status = b["status"]
                # 主题样式显式给前景/背景，深浅终端都不依赖默认背景色；默认值等同历史配色。
                style = (self.theme.tool_style if status in ("运行中", "待审批·未执行")
                         else self.theme.tool_style_ok if status == "完成"
                         else self.theme.tool_style_error)
                content = safe_text(b.get("text", "等待工具返回…"))
                warnings = ""
                if b["name"] == "bash" and "output" in b.get("meta", {}):
                    from .render import bash_output
                    content, warnings = bash_output(b["meta"], max(1, width - 6), expanded=b["expanded"])
                elif not b["expanded"]:
                    content = tool_preview(content, max(1, width - 6), lines=self.display.tool_preview_lines)
                    if self.interactive:
                        content = content.replace("--verbose-tools 查看完整返回", "Ctrl+O 最近工具展开/收起")
                args = safe_text(b["arguments"]) if b["expanded"] else tool_preview(safe_text(b["arguments"]), max(1, width - 6), lines=3)
                footer = f"{status} · {b['elapsed']:.2f}s" if "elapsed" in b else status
                footer += " · Ctrl+O 最近工具展开/收起" if self.interactive else " · --verbose-tools 完整返回"
                parts.append(Padding(Panel(Group(Text(f"{b['name']}  {args}", style="bold"),
                    Text(content), Text(warnings), Text(footer, style="italic")),
                    style=style, border_style=style, padding=(1, 1)), (0, 0, 1, 0)))
            else:
                parts.append(Text(safe_text(b["text"]), style="dim"))
        return Group(*parts)

    def ansi_lines(self, width):
        key = (self.version, width)
        if self._cache is None or self._cache[0] != key:
            stream = StringIO()
            c = Console(file=stream, width=max(1, width), height=1000, force_terminal=True, color_system="truecolor", legacy_windows=False)
            c.print(self.renderable(width, include_recent_tool=True))
            self._cache = (key, stream.getvalue().splitlines())
        return self._cache[1]

    def formatted(self, width, height):
        lines = self.ansi_lines(width)
        self.offset = min(self.offset, max(0, len(lines) - height))
        end = max(0, len(lines) - self.offset)
        start = max(0, end - height)
        window = lines[start:end]
        # 交互区默认贴底显示；内容超出视口时明确提示上方仍有内容，可 PageUp 找回。
        if self.interactive and start > 0 and height > 1:
            window = [f"… 上方还有 {start} 行，PageUp 浏览"] + window[-(height - 1):]
        return ANSI("\n".join(window))
