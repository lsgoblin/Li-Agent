"""用于聊天工具卡片的逐行 Diff 视口。"""

from rich.cells import cell_len, set_cell_size
from rich.console import Group
from rich.panel import Panel
from rich.segment import Segment
from rich.text import Text


class EditDiff:
    def __init__(self, details):
        from coding_agent.host.console.preview import terminal_text

        self.path = terminal_text(details["path"]).replace("\n", r"\n").replace("\t", r"\t")
        self.added = details["added"]
        self.removed = details["removed"]
        self.rows = [
            (mark, old, new, terminal_text(code).expandtabs(4))
            for mark, old, new, code in details["rows"]
        ]
        self.number_width = max(2, len(str(max(
            (max(old or 0, new or 0) for _, old, new, _ in self.rows), default=0,
        ))))
        self.code_width = max((cell_len(code) for mark, _, _, code in self.rows if mark != "@"), default=0)
        self.expanded = False
        self.top = 0
        self.left = 0
        self.page_size = 1

    def move(self, *, lines=0, pages=0, columns=0):
        if self.expanded:
            self.top = max(0, self.top + lines + pages * self.page_size)
            self.left = max(0, self.left + columns)

    def render(self, width, height, theme, *, focused, details=(), hint=""):
        inner = max(1, width - 4)
        if theme.name == "mono":
            added_style = removed_style = "bold"
        elif theme.name == "light":
            added_style, removed_style = "#15582d on #e2f3e7", "#902035 on #f8e4e7"
        else:
            added_style, removed_style = "#a3efb2 on #183d2c", "#ffc0c8 on #4b2a34"

        marker = "▾" if self.expanded else "▸"
        counts = f"+{self.added}", f"−{self.removed}"
        title_width = inner - sum(map(len, counts)) - 3
        header = Text(f"{marker} edit  {self.path}", style="bold reverse" if focused else "bold", no_wrap=True)
        if title_width > 0:
            header.truncate(title_width, overflow="ellipsis", pad=True)
            header.append("  ")
        else:
            header = Text(no_wrap=True)
        header.append(counts[0], added_style).append(" ").append(counts[1], removed_style)
        header.truncate(inner, overflow="crop")

        content = [header]
        if self.expanded:
            gutter = min(self.number_width * 2 + 5, max(0, inner - 1))
            code_width = inner - gutter
            page = max(0, height - 4)
            top = min(self.top, max(0, len(self.rows) - max(1, page)))
            left = min(self.left, max(0, self.code_width - code_width))
            if focused:
                self.top, self.left = top, left
                self.page_size = max(1, page)
            for mark, old, new, code in self.rows[top:top + page]:
                if mark == "@":
                    content.append(Text(set_cell_size(code, inner), style="bold", no_wrap=True))
                    continue
                numbers = f"{old or '':>{self.number_width}} {new or '':>{self.number_width}}  {mark} "
                _, visible = Segment(code).split_cells(left)
                style = {"+": added_style, "-": removed_style}.get(mark, "")
                content.append(Text(set_cell_size(numbers, gutter) + set_cell_size(visible.text, code_width),
                                    style=style, no_wrap=True))
            end = min(len(self.rows), top + page)
            footer = f"行 {top + 1}–{end} / {len(self.rows)}" if page and self.rows else f"共 {len(self.rows)} 行"
            if left:
                footer += f" · 列 {left + 1}"
        else:
            footer = "Enter 展开 · Tab 切换 · Esc 返回" if focused else ""

        if footer and height >= 4:
            if self.expanded and focused:
                for hint in ("Esc 返回", "Tab 切换", "↑↓ 滚动", "←→ 横移", "PgUp/PgDn 翻页"):
                    if cell_len(footer + " · " + hint) <= inner:
                        footer += " · " + hint
            content.append(Text(footer, style="dim", no_wrap=True, overflow="crop"))

        if height < 3:
            return header
        content.extend(details)
        if hint:
            content.append(Text(hint, style="dim"))
        return Panel(Group(*content), style=theme.tool_style, border_style=theme.tool_style,
                     padding=(0, 1))
