"""创建或完整覆盖工作区中的 UTF-8 文本文件。"""

import os
import shutil
from pathlib import Path

from agent_core.tools import Tool, ToolResult
from coding_agent.core.disk import run_disk, staged_write
from coding_agent.core.safety import Decision, SafetyPolicy


def _write_text(path: str, content: str, workspace_root: str, full_access: bool = False) -> ToolResult:
    target = (Path(workspace_root).resolve() / path).resolve()
    if SafetyPolicy(workspace_root, full_access).check_path(target) is not Decision.ALLOW:
        return ToolResult(False, "路径不在可访问的工作区内。")

    exists = target.exists()
    if exists and not target.is_file():
        return ToolResult(False, "目标必须是文件路径。")

    data = content.encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    with staged_write(target, data) as temporary:
        if exists:
            shutil.copymode(target, temporary)
        os.replace(temporary, target)

    action = "已覆盖" if exists else "已创建"
    return ToolResult(True, f"{action} {path}（{len(data)} 字节）。",
                      meta={"bytes_written": len(data)})


async def execute(path: str, content: str, *, workspace_root: str, full_access: bool = False) -> ToolResult:
    if not isinstance(path, str) or not path.strip():
        return ToolResult(False, "path 必须是非空字符串。")
    if not isinstance(content, str) or "\x00" in content:
        return ToolResult(False, "content 必须是不含空字节的文本。")

    try:
        return await run_disk(_write_text, path, content, workspace_root, full_access)
    except (OSError, RuntimeError, ValueError) as exc:
        return ToolResult(False, f"写入失败：{path}，原因：{exc}")


WRITE = Tool(
    name="write",
    description="创建或完整覆盖 UTF-8 文本文件，自动创建父目录。局部替换请用 edit。",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "工作区内的文件路径"},
            "content": {"type": "string", "description": "完整文件内容，可为空字符串"},
        },
        "required": ["path", "content"],
    },
    execute=execute,
)
