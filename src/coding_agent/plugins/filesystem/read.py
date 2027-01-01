"""read 工具：按路径读文件，带行号，支持区间。"""
from __future__ import annotations

import os
from pathlib import Path
from coding_agent.host.file_access import open_regular

from coding_agent.host.disk import run_disk
from coding_agent.host.safety import Decision, SafetyPolicy, protected

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "工作区内文件路径，或已授权技能目录中的绝对文件路径"},
        "offset": {"type": "integer", "description": "起始行，1 开始", "default": 1},
        "limit": {"type": "integer", "description": "最多读多少行", "default": 400},
    },
    "required": ["path"],
}


def _read_text(target: Path, offset: int, limit: int, *, skill_catalog=None, requested=None) -> ToolResult:
    selected = []
    total = 0
    end = offset + limit - 1

    with open_regular(target, text=True) as file:
        if skill_catalog is not None:
            if skill_catalog.resolve_read(requested) != target:
                return ToolResult(False, "技能只读授权已失效。")
            if os.fstat(file.fileno()).st_size > 1024 * 1024:
                return ToolResult(False, "技能资源超过 1 MiB；请拆分文本后重试。")
        for total, line in enumerate(file, start=1):
            if "\x00" in line:
                return ToolResult(
                    False, "文件包含二进制内容，无法按文本读取。"
                )

            if offset <= total <= end:
                text = line.rstrip("\r\n")
                selected.append(f"{total}: {text}")
        if skill_catalog is not None:
            if (skill_catalog.resolve_read(requested) != target
                    or not os.path.samestat(os.fstat(file.fileno()), target.stat())):
                return ToolResult(False, "读取期间技能路径变化，请重新加载。")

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


async def execute(path: str,offset: int = 1,limit: int = 400,*,workspace_root: str, full_access: bool = False, skill_catalog=None) -> ToolResult:
    if not isinstance(path, str) or not path:
        return ToolResult(False, "path 必须是非空字符串。")

    if (
        type(offset) is not int
        or type(limit) is not int
        or offset < 1
        or limit < 1
    ):
        return ToolResult(False, "offset 和 limit 必须是正整数。")

    policy = SafetyPolicy(workspace_root, full_access)
    try:
        requested = Path(workspace_root).resolve() / path
        target = requested.resolve()
        if protected(target) or protected(requested):
            return ToolResult(False, "受保护的文件路径。")
        external = policy.check_path(requested, expected=target) is not Decision.ALLOW
        target = skill_catalog.resolve_read(requested) if external and skill_catalog is not None else target
        if external and (skill_catalog is None or target is None):
            return ToolResult(False, f"路径不在可访问的工作区或已授权技能目录内：{path}")
        return await run_disk(
            _read_text, target, offset, limit,
            skill_catalog=skill_catalog if external else None, requested=requested,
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
    parallel_safe=True,
)
