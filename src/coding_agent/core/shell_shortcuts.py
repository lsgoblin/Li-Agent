"""chat 的 ``!`` / ``!!`` shell 快捷入口：解析与有界上下文格式。

只有用户空闲时显式提交、且整条消息以标记开头的输入才会被识别；这里不负责
执行，也不解析模型输出、模板展开或排队正文。``!`` 的结果可由调用方加入下一次
普通消息的上下文，``!!`` 只本地显示。
"""

from __future__ import annotations

from html import escape

MAX_CONTEXT_BYTES = 50 * 1024
_OPEN = "<shell_output>\n"
_CLOSE = "\n</shell_output>\n\n"


def parse_shell_shortcut(text: str) -> tuple[str, str] | None:
    """返回 ``(kind, command)``；kind 为 ``context``（!）或 ``local``（!!）。"""
    stripped = text.strip()
    if stripped.startswith("!!"):
        return "local", stripped[2:].strip()
    if stripped.startswith("!"):
        return "context", stripped[1:].strip()
    return None


def _render(entry: dict) -> str:
    ok = "true" if entry.get("ok") else "false"
    return (f'<shell command="{escape(str(entry["command"]), quote=True)}" ok="{ok}">\n'
            f'{entry["output"]}\n</shell>')


def add_shell_entry(entries: list[dict], command: str, output: str, *, ok: bool) -> None:
    """加入一条已执行命令的结果，并按总字节上限保留最近的条目。"""
    entries.append({"command": command, "output": output, "ok": ok})
    kept: list[dict] = []
    total = 0
    for entry in reversed(entries):
        size = len(_render(entry).encode("utf-8"))
        if kept and total + size > MAX_CONTEXT_BYTES:
            break
        kept.append(entry)
        total += size
    entries[:] = list(reversed(kept))


def format_shell_context(entries: list[dict]) -> str:
    """把待注入的 shell 结果格式化为下一次普通用户消息的前缀。"""
    if not entries:
        return ""
    return _OPEN + "\n".join(_render(entry) for entry in entries) + _CLOSE
