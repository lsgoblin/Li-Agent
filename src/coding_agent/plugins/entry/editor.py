"""外部编辑器：编辑当前输入区文本后放回同一输入区，不直接提交。"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.document import Document


def resolve_editor() -> str | None:
    """优先 VISUAL/EDITOR；Windows 回退 notepad，其他平台回退常见编辑器。"""
    for name in ("VISUAL", "EDITOR"):
        value = os.environ.get(name)
        if value:
            return value
    if os.name == "nt":
        return "notepad"
    for name in ("editor", "nano", "vi"):
        found = shutil.which(name)
        if found:
            return found
    return None


def editor_arguments(editor: str) -> list[str]:
    # Windows 路径含反斜杠，不能用 POSIX 规则拆分会把分隔符吃掉。
    return shlex.split(editor, posix=os.name != "nt")


async def open_in_editor(buffer, notify) -> None:
    """打开外部编辑器；成功时把结果写回 buffer，保留输入区状态。"""
    editor = resolve_editor()
    if not editor:
        notify("未找到外部编辑器；请设置 VISUAL 或 EDITOR 后重试。")
        return
    try:
        arguments = editor_arguments(editor)
    except ValueError as exc:
        notify(f"外部编辑器配置无效：{exc}")
        return
    path: Path | None = None
    try:
        with NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8", newline="") as handle:
            handle.write(buffer.text)
            path = Path(handle.name)

        def run():
            try:
                return subprocess.call([*arguments, str(path)])
            except OSError as exc:
                return exc

        result = await run_in_terminal(run)
        if isinstance(result, OSError):
            notify(f"无法启动外部编辑器 {editor!r}：{result}")
            return
        if result != 0:
            notify(f"外部编辑器退出码 {result}；保留原输入。")
            return
        text = path.read_text(encoding="utf-8")
        buffer.document = Document(text, len(text))
        notify("已从外部编辑器返回输入区；按 Enter 提交。")
    except (OSError, UnicodeError) as exc:
        notify(f"外部编辑器读写失败：{exc}")
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
