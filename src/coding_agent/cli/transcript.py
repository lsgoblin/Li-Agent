"""纯展示状态：Rich 消息块与 prompt_toolkit 共用，不参与执行或持久化。"""
from io import StringIO

from prompt_toolkit.formatted_text import ANSI
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

from coding_agent.host.session.export import mcp_arguments, safe_text, redact
from coding_agent.host.config import Config
from coding_agent.host.ui_settings import DEFAULT_UI
from .edit_diff import EditDiff


TERMINAL_MARKDOWN_THEME = Theme({"markdown.code": "bold cyan"})


class SafeMarkdown(Markdown):
    """解析 Markdown 后再次过滤字符实体生成的终端控制码。"""

    def __rich_console__(self, console, options):
        for segment in super().__rich_console__(console, options):
            yield segment._replace(text=safe_text(segment.text))


def field_text(text):
    """动态字段不能在操作面板上自行起行或插入制表符。"""
    return safe_text(text).replace("\n", "\\n").replace("\t", "\\t")


def _display_args(name, raw):
    if name.startswith("mcp__"):
        return mcp_arguments(raw, Config.export_secrets_from_env())
    return raw


class Transcript:
    def __init__(self, *, verbose=False, interactive=False, full_screen=False, ui=None):
        self.blocks = []
        self.committed = 0
        self.verbose = verbose
        self.interactive = interactive
        self.full_screen = full_screen
        self.ui = ui or DEFAULT_UI
        self.theme = self.ui.theme
        self.display = self.ui.display
        self.history_key = "F7"
        self.top = None
        self.show_history = False
        self._screen_start = self._screen_bottom = 0
        self._screen_titles = {}
        self._tool_anchor = None
        self._stable_end = 0
        self._stable_cache = None
        self.review_index: int | None = None
        self.version = 0
        self._cache = None

    def visible_blocks(self):
        """已提交给终端滚动区的块不再参与布局内渲染。"""
        return self.blocks[self.committed:]

    def has_visible_content(self):
        return (self.review_index is not None or self.show_history or
                self.committed < len(self.blocks))

    def has_live_tools(self):
        return self._latest_pending_tool() is not None

    def _latest_pending_tool(self):
        return next((block for block in reversed(self.visible_blocks()) if block["kind"] == "tool"), None)

    def commit(self):
        """把当前全部块标记为已提交；调用方负责先打印它们。"""
        if self.committed == len(self.blocks):
            return
        self.committed = len(self.blocks)
        self.version += 1
        if not self.show_history:
            self.top = self._tool_anchor = None
        self.freeze_history()

    def toggle_history(self):
        self.show_history = not self.show_history
        self.top = self._tool_anchor = None
        self.version += 1

    def notice(self, text):
        self.blocks.append({"kind": "notice", "text": text})
        self.version += 1

    def freeze_history(self):
        self._stable_end = len(self.blocks)
        self._stable_cache = None

    def restore_history(self, messages):
        from coding_agent.host.session.input_history import display_user_message

        pending = {}
        secrets = Config.export_secrets_from_env()
        for raw in messages:
            message = {k: redact(v, secrets) if k in {"reasoning_content", "content", "tool_calls"} else v
                       for k, v in raw.items()}
            role = message["role"]
            if role == "user":
                self.user(display_user_message(message), images=message.get("images"))
            elif role == "assistant":
                for field, kind in (("reasoning_content", "reasoning_delta"), ("content", "text_delta")):
                    if text := message.get(field):
                        self.blocks.append({"kind": kind, "text": text})
                for call in message.get("tool_calls") or ():
                    function = call["function"]
                    block = {"kind": "tool", "name": function["name"], "arguments": _display_args(function["name"], function["arguments"]),
                             "status": "结果未确认", "text": "无已保存结果", "expanded": self.verbose}
                    pending[call["id"]] = block
                    self.blocks.append(block)
            elif role == "tool" and (block := pending.pop(message["tool_call_id"], None)) is not None:
                text = message["content"]
                status = ("待审批·未执行" if message.get("approval_required") else
                          "失败" if text.startswith("工具执行失败：") else "已记录")
                block.update(status=status, text=text)
        self.version += 1
        self.freeze_history()

    def tool_timeline(self):
        number = 0
        for block in self.blocks:
            if block["kind"] == "tool":
                number += 1
                elapsed = f" · {block['elapsed']:.2f}s" if "elapsed" in block else ""
                yield f"{number:>2}  {field_text(block['name'])} · {block['status']}{elapsed}"
        if not number:
            yield "暂无工具调用"

    def scroll(self, lines):
        self._tool_anchor = None
        top = max(0, self._screen_start + lines)
        self.top = top if top < self._screen_bottom else None

    def user(self, text, images=None):
        suffix = ""
        if images:
            from coding_agent.host.images import display_marker
            suffix = "\n" + display_marker(images)
        self.blocks.append({"kind": "user", "text": f"你 > {text}{suffix}"})
        self.version += 1
        if not self.show_history:
            self.top = self._tool_anchor = None

    def delta(self, kind, text, message_index):
        if self.committed == len(self.blocks) or self.blocks[-1].get("key") != (kind, message_index):
            self.blocks.append({"kind": kind, "key": (kind, message_index), "text": ""})
        self.blocks[-1]["text"] += text
        self.version += 1

    def tool(self, data, *, ended=False):
        key = data.get("display_id", data["tool_call_id"])
        block = next((b for b in reversed(self.blocks) if b.get("id") == key), None)
        if block is None:
            block = {"kind": "tool", "id": key, "name": data["tool_name"],
                     "arguments": _display_args(data["tool_name"], data.get("arguments", "")), "expanded": self.verbose}
            self.blocks.append(block)
        block.update(status="跳过" if data.get("skipped") else "运行中")
        if data.get("result") is not None:
            block["meta"] = dict(data["result"].meta)
            block["meta"].pop("edit_diff", None)
        if not ended and data.get("result") is not None:
            block.update(text=data["result"].content, elapsed=data.get("elapsed", 0))
            if block["meta"].get("delegation_status") == "waiting_approval":
                block["status"] = "待审批·未执行"
        if ended:
            result = data.get("result")
            block.update(status=("中止·结果未确认" if result is None else
                "跳过" if data.get("skipped") else "待审批·未执行" if result.meta.get("requires_approval") else
                "超时" if result.meta.get("timed_out") else
                "完成" if result.ok else "失败"),
                text=result.to_message() if result is not None else block.get("text", "") + "\n请核对会话状态，禁止自动重放。",
                elapsed=data.get("elapsed", 0))
            if result is None and block.get("meta", {}).get("delegation_status") == "cancelled":
                block["status"] = "已取消·结果未确认"
            if self.interactive and result is not None and result.ok and block["name"] == "edit":
                if diff := result.meta.get("edit_diff"):
                    block["diff"] = EditDiff(diff)
        self.version += 1

    def toggle_tool(self):
        block = self._latest_pending_tool()
        if block is None and self.show_history:
            block = next((b for b in reversed(self.blocks) if b["kind"] == "tool"), None)
        if block is None:
            return
        if diff := block.get("diff"):
            diff.expanded = not diff.expanded
        else:
            block["expanded"] = not block["expanded"]
        self.top = None
        self._tool_anchor = block if self.show_history else None
        self._tool_changed()

    def tool_at_title(self, row):
        return self._screen_titles.get(row)

    def toggle_tool_details(self, block):
        block["expanded"] = not block["expanded"]
        self._tool_anchor = block if block["expanded"] else None
        self._tool_changed()

    def _tool_changed(self):
        self.version += 1
        self._stable_cache = None

    def has_edit_diff(self):
        return any("diff" in block for block in self.blocks)

    def select_diff(self, step=0):
        cards = [index for index, block in enumerate(self.blocks) if "diff" in block]
        if not cards:
            return False
        if self.review_index is None:
            self.review_index = cards[-1]
        else:
            position = cards.index(self.review_index)
            self.review_index = cards[(position + step) % len(cards)]
        self.version += 1
        return True

    def end_review(self):
        self.review_index = None
        self.version += 1

    def toggle_diff(self):
        diff = self.blocks[self.review_index]["diff"]
        diff.expanded = not diff.expanded
        self.version += 1
        self._stable_cache = None

    def move_diff(self, **displacement):
        self.blocks[self.review_index]["diff"].move(**displacement)
        self.version += 1

    def renderable(self, width, *, interactive_cards=None):
        return Group(*(part for part, _, _ in self._render_blocks(width, interactive_cards=interactive_cards)))

    def _render_blocks(self, width, *, review_height=None,
                       start=None, stop=None, interactive_cards=None, preview_chars=None):
        if interactive_cards is None:
            interactive_cards = self.interactive
        focused_index = self.review_index if review_height is not None else None
        if start is None:
            start = self.committed if focused_index is None else focused_index
        blocks = self.blocks[start:stop]
        for index, block in enumerate(blocks, start):
            if review_height is not None and index - start >= review_height:
                break
            kind = block["kind"]
            if preview_chars and kind in ("text_delta", "reasoning_delta"):
                block = {**block, "text": block["text"][-preview_chars:]}
            if kind == "user":
                part = Padding(Text(safe_text(block["text"]), style=self.theme.user_style), (1, 0))
            elif kind == "text_delta":
                part = Padding(SafeMarkdown(safe_text(block["text"]), hyperlinks=False, code_theme=self.theme.code_theme), (1, 0))
            elif kind == "reasoning_delta":
                if not self.display.show_reasoning:
                    continue
                part = Padding(Text("thinking\n" + safe_text(block["text"]), style=self.theme.reasoning_style), (1, 1))
            elif kind == "tool":
                if diff := block.get("diff"):
                    focused = index == focused_index
                    height = review_height if focused else 9
                    details = self._tool_details(block, width, interactive_cards) if block["expanded"] and not focused else ()
                    footer = self._tool_hint(interactive_cards) if not focused else ""
                    part = diff.render(width, height, self.theme, focused=focused, details=details, hint=footer)
                    yield part, block, 1
                else:
                    status = block["status"]
                    style = (self.theme.tool_style if status in ("运行中", "待审批·未执行")
                             else self.theme.tool_style_ok if status == "完成"
                             else self.theme.tool_style_error)
                    details = self._tool_details(block, width, interactive_cards, hint=True)
                    part = Panel(Group(*details), style=style, border_style=style, padding=(1, 1))
                    yield Padding(part, (0, 0, 1, 0)), block, 2
                continue
            else:
                part = Text(safe_text(block["text"]), style="dim")
            yield part, None, None

    def _tool_hint(self, interactive_cards):
        if interactive_cards:
            return "双击标题展开 / 收起"
        if self.interactive:
            return f"{self.history_key} 交互历史"
        return "--verbose-tools 完整返回"

    def _tool_details(self, block, width, interactive_cards, *, hint=False):
        from .render import bash_output, tool_preview

        content = safe_text(block.get("text", "等待工具返回…"))
        inner = max(1, width - 6)
        expanded = block["expanded"]
        preview_hint = "" if self.interactive else "--verbose-tools 查看完整返回"
        warnings = ""
        if block["name"] == "bash" and "output" in block.get("meta", {}):
            content, warnings = bash_output(block["meta"], inner, expanded=expanded)
        elif not expanded:
            content = tool_preview(content, inner, lines=self.display.tool_preview_lines, hint=preview_hint)
        args = safe_text(block["arguments"])
        if not expanded:
            args = tool_preview(args, inner, lines=3, hint=preview_hint)
        status = block["status"]
        footer = f"{status} · {block['elapsed']:.2f}s" if "elapsed" in block else status
        if hint:
            footer += " · " + self._tool_hint(interactive_cards)
        return [Text(f"{field_text(block['name'])}  {args}", style="bold"), Text(content), Text(warnings),
                Text(footer, style="italic")]

    def live_lines(self, width, height):
        """仅为 Live 预览排版最近一屏，结束时仍以完整块渲染 Markdown。"""
        lines = []
        for index in range(len(self.blocks) - 1, self.committed - 1, -1):
            part, _ = self._render_lines(width, start=index, stop=index + 1,
                                         preview_chars=max(1, width) * (height + 1))
            lines[:0] = part
            if len(lines) >= height:
                break
        return lines[-height:]

    def ansi_lines(self, width):
        return self._ansi_frame(width)[0]

    def _ansi_frame(self, width, *, review_height=None):
        key = (self.version, width, review_height)
        if self._cache is None or self._cache[0] != key:
            if (self.full_screen or self.show_history) and self._stable_end and review_height is None:
                history_key = (self.ui, width)
                if self._stable_cache is None or self._stable_cache[0] != history_key:
                    self._stable_cache = (history_key, self._render_lines(width, start=0, stop=self._stable_end))
                lines, titles = self._stable_cache[1]
                if self._stable_end < len(self.blocks):
                    tail, tail_titles = self._render_lines(width, start=self._stable_end)
                    titles = {**titles, **{len(lines) + row: block for row, block in tail_titles.items()}}
                    lines = lines + tail
            else:
                lines, titles = self._render_lines(
                    width, review_height=review_height,
                    start=0 if (self.full_screen or self.show_history) and review_height is None else None)
            self._cache = key, (lines, titles)
        return self._cache[1]

    def _render_lines(self, width, **options):
        stream = StringIO()
        console = Console(file=stream, width=max(1, width), height=1000, force_terminal=True,
                          color_system="truecolor", legacy_windows=False, theme=TERMINAL_MARKDOWN_THEME)
        lines, titles = [], {}
        for part, tool, title_offset in self._render_blocks(width, **options):
            console.print(part)
            if tool is not None:
                titles[len(lines) + title_offset] = tool
            lines.extend(stream.getvalue().splitlines())
            stream.seek(0)
            stream.truncate()
        return lines, titles

    def formatted(self, width, height):
        if self.review_index is not None:
            self._screen_titles = {}
            lines, _ = self._ansi_frame(width, review_height=height)
            return ANSI("\n".join(lines[:height]))
        lines, titles = self._ansi_frame(width)
        if self.show_history and not lines:
            self._screen_titles = {}
            self._screen_start = self._screen_bottom = 0
            return ANSI("暂无聊天记录")
        bottom = max(0, len(lines) - height)
        top = self.top
        if self._tool_anchor is not None:
            title_margin = 1 if height > 1 else 0
            top = next((max(0, row - title_margin) for row, block in titles.items()
                        if block is self._tool_anchor), top)
        start = bottom if top is None else min(bottom, top)
        end = start + height
        self._screen_start, self._screen_bottom = start, bottom
        self._screen_titles = {row - start: tool for row, tool in titles.items() if start <= row < end}
        return ANSI("\n".join(lines[start:end]))
