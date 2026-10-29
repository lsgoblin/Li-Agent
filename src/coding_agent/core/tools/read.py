"""read 工具：按路径读文件，带行号，支持区间。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from coding_agent.core.safety import Decision, SafetyPolicy

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "相对工作目录的文件路径"},
        "offset": {"type": "integer", "description": "起始行，1 开始", "default": 1},
        "limit": {"type": "integer", "description": "最多读多少行", "default": 400},
    },
    "required": ["path"],
}


def _read_text(target: Path, offset: int, limit: int) -> ToolResult:
    selected = []
    total = 0
    end = offset + limit - 1

    with target.open("r", encoding="utf-8-sig") as file:
        for total, line in enumerate(file, start=1):
            if "\x00" in line:
                return ToolResult(
                    False, "文件包含二进制内容，无法按文本读取。"
                )

            if offset <= total <= end:
                text = line.rstrip("\r\n")
                selected.append(f"{total}: {text}")

    if total == 0 and offset == 1:
        return ToolResult(True, "文件为空。")

    if offset > total:
        return ToolResult(
            False,
            f"起始行 {offset} 超出文件范围，文件共 {total} 行。",
        )

    remaining = max(total - end, 0)
    if remaining:
        selected.append(f"（后续还有 {remaining} 行未显示）")

    return ToolResult(
        True,
        "\n".join(selected),
        meta={"total_lines": total},
    )


async def execute(path: str,offset: int = 1,limit: int = 400,*,workspace_root: str,) -> ToolResult:
    if not isinstance(path, str) or not path:
        return ToolResult(False, "path 必须是非空字符串。")

    if (
        type(offset) is not int
        or type(limit) is not int
        or offset < 1
        or limit < 1
    ):
        return ToolResult(False, "offset 和 limit 必须是正整数。")

    policy = SafetyPolicy(workspace_root=workspace_root)
    if policy.check_path(path) is not Decision.ALLOW:
        return ToolResult(
            False, f"路径不在可访问的工作区内：{path}"
        )

    try:
        target = (Path(workspace_root).resolve() / path).resolve()
        return await asyncio.to_thread(
            _read_text, target, offset, limit
        )
    except FileNotFoundError:
        return ToolResult(False, f"文件不存在：{path}")
    except UnicodeDecodeError:
        return ToolResult(False, f"无法按 UTF-8 文本读取：{path}")
    except (OSError, RuntimeError, ValueError) as exc:
        return ToolResult(
            False, f"读取失败：{path}，原因：{exc}"
        )


READ = Tool(
    name="read",
    description="读取文件内容，返回带行号的文本。大文件会被截断，截断时会提示剩余行数。",
    parameters=SCHEMA,
    execute=execute,
)
