"""Bounded, control-safe display shared by streaming and transcript rendering."""

from rich.console import Console
from rich.text import Text

from coding_agent.host.session.export import safe_text

status_console = Console(stderr=True)


def field_text(text):
    """动态字段不能在操作面板上自行起行或插入制表符。"""
    return safe_text(text).replace("\n", "\\n").replace("\t", "\\t")


def terminal_text(text: str) -> str:
    """将终端控制码变为可见文本，保留换行和制表符。"""
    return safe_text(text)


def tool_preview(text: str, width: int, *, lines: int = 12, hint: str = "--verbose-tools 查看完整返回") -> str:
    wrapped = Text(terminal_text(text)).wrap(status_console, max(1, width), overflow="fold")
    if len(wrapped) <= lines:
        return "\n".join(line.plain for line in wrapped)
    head = lines * 2 // 3
    suffix = f"；{hint}" if hint else ""
    return ("\n".join(line.plain for line in wrapped[:head])
            + f"\n…（省略 {len(wrapped) - lines} 个显示行{suffix}）\n"
            + "\n".join(line.plain for line in wrapped[-(lines - head):]))


def bash_output(meta, width, *, expanded=False):
    output = terminal_text(meta.get("output", "")) or "(无输出)"
    wrapped = Text(output).wrap(status_console, max(1, width), overflow="fold")
    if not expanded and len(wrapped) > 5:
        output = f"…（此前省略 {len(wrapped) - 5} 个显示行）\n" + "\n".join(line.plain for line in wrapped[-5:])
    warnings = []
    truncation = meta.get("truncation", {})
    if truncation.get("truncated"):
        if truncation["last_line_partial"]:
            warnings.append("输出截断：末行仅显示尾部")
        else:
            end = truncation["total_lines"]
            warnings.append(f"输出截断：显示 {end - truncation['output_lines'] + 1}～{end} / {end} 行")
    if meta.get("full_output_path"):
        warnings.append("完整日志：" + field_text(meta["full_output_path"]))
    if meta.get("timed_out"):
        warnings.append("命令执行超时")
    if meta.get("cancelled"):
        warnings.append("命令已中止，结果未确认")
    if meta.get("exit_code") is not None:
        warnings.append(f"exit_code={meta['exit_code']}")
    return output, "\n".join(warnings)
