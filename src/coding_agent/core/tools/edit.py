"""edit 工具：用 old_string / new_string 精确替换 —— 整个项目最容易翻车的地方。

为什么不用行号：模型给的行号几乎总是偏的，改一次代码行号全变。
为什么要求唯一匹配：不唯一的替换等于盲改，宁可报错让它补上下文。

匹配失败的返回信息必须能让模型自救：
    未找到该文本。文件里最接近的一段在第 42 行：
    <相关片段>
"""
from __future__ import annotations

import hashlib
import os
import shutil
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path
from coding_agent.core.disk import run_disk, staged_write
from coding_agent.core.safety import Decision, SafetyPolicy
from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "相对工作目录的文件路径"},
        "old_string": {
            "type": "string",
            "description": "要被替换的原文，必须与文件内容逐字一致且在同文件中唯一出现",
        },
        "new_string": {"type": "string", "description": "替换后的内容"},
    },
    "required": ["path", "old_string", "new_string"],
}


def _edit_diff(path: str, before: str, after: str) -> dict:
    def lines(text):
        chunks = text.split("\n")
        return [chunk + "\n" for chunk in chunks[:-1]] + ([chunks[-1]] if chunks[-1] else [])

    old, new = lines(before), lines(after)
    prefix = 0
    for left, right in zip(old, new):
        if left != right:
            break
        prefix += 1
    suffix = 0
    common = min(len(old), len(new)) - prefix
    while suffix < common and old[-suffix - 1] == new[-suffix - 1]:
        suffix += 1

    context = 3
    start = max(0, prefix - context)
    trailing = max(0, suffix - context)
    old, new = old[start:len(old) - trailing], new[start:len(new) - trailing]

    def line_range(first, stop):
        size = stop - first
        begins = start + first + bool(size)
        return str(begins) if size == 1 else f"{begins},{size}"

    rows = []
    added = removed = 0

    def row(mark, old_number, new_number, line):
        code = line[:-2] if line.endswith("\r\n") else line.removesuffix("\n")
        rows.append([mark, old_number, new_number, code])
        if mark != " " and not line.endswith("\n"):
            rows.append(["@", None, None, "\\ 文件末尾无换行"])

    matcher = SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(context):
        old_range = line_range(group[0][1], group[-1][2])
        new_range = line_range(group[0][3], group[-1][4])
        rows.append(["@", None, None, f"@@ -{old_range} +{new_range} @@"])
        for tag, old_start, old_end, new_start, new_end in group:
            if tag == "equal":
                for offset, line in enumerate(old[old_start:old_end]):
                    row(" ", start + old_start + offset + 1, start + new_start + offset + 1, line)
                continue
            removed += old_end - old_start
            added += new_end - new_start
            for index in range(old_start, old_end):
                row("-", start + index + 1, None, old[index])
            for index in range(new_start, new_end):
                row("+", None, start + index + 1, new[index])
    return {"path": path, "added": added, "removed": removed, "rows": rows}


def _edit_text(target: Path, old_string: str, new_string: str, path: str) -> ToolResult:
    before = target.read_bytes()
    if b"\x00" in before:
        return ToolResult(False, "文件包含二进制内容，无法按文本编辑。")

    text = before.decode("utf-8")

    # 将替换文本的换行符适配为文件已有的风格。
    newline = "\r\n" if "\r\n" in text else "\n"
    old = old_string.replace("\r\n", "\n").replace("\n", newline)
    new = new_string.replace("\r\n", "\n").replace("\n", newline)

    start = text.find(old)
    if start < 0:
        lines = text.splitlines()
        query = next(
            (line for line in old.splitlines() if line.strip()), old
        )
        closest = get_close_matches(query, lines, n=1, cutoff=0.4)
        hint = "请先用 read 重新读取文件并补充上下文。"

        if closest:
            number = lines.index(closest[0]) + 1
            hint = (
                f"接近目标首行的位置在第 {number} 行：\n"
                f"{closest[0][:200]}\n"
                "请先用 read 核对附近内容。"
            )

        return ToolResult(False, f"未找到 old_string。\n{hint}")

    # 从下一个字符继续找，也能检测到重叠匹配。
    if text.find(old, start + 1) >= 0:
        return ToolResult(
            False, "old_string 出现多次，请补充上下文以唯一定位。"
        )

    if old == new:
        return ToolResult(False, "新旧文本相同，无需修改。")

    revised = text[:start] + new + text[start + len(old):]
    updated = revised.encode("utf-8")
    diff = _edit_diff(path, text, revised)

    with staged_write(target, updated) as temp_path:
        shutil.copymode(target, temp_path)

        if target.read_bytes() != before:
            return ToolResult(
                False, "文件在编辑期间发生变化，请重新读取后再试。"
            )

        os.replace(temp_path, target)

    number = text.count("\n", 0, start) + 1

    return ToolResult(
        True,
        f"已修改：{target.name}，替换位置从第 {number} 行开始。",
        meta={
            "before_sha256": hashlib.sha256(before).hexdigest(),
            "after_sha256": hashlib.sha256(updated).hexdigest(),
            "edit_diff": diff,
        },
    )


async def execute(
    path: str,
    old_string: str,
    new_string: str,
    *,
    workspace_root: str, full_access: bool = False,
) -> ToolResult:
    if not isinstance(path, str) or not path:
        return ToolResult(False, "path 必须是非空字符串。")

    if not isinstance(old_string, str) or not old_string:
        return ToolResult(False, "old_string 必须是非空字符串。")

    if not isinstance(new_string, str):
        return ToolResult(False, "new_string 必须是字符串。")

    if "\x00" in old_string or "\x00" in new_string:
        return ToolResult(False, "替换文本不能包含空字节。")

    policy = SafetyPolicy(workspace_root, full_access)
    try:
        target = (Path(workspace_root).resolve() / path).resolve()
        if policy.check_path(target) is not Decision.ALLOW:
            return ToolResult(False, f"路径不在可访问的工作区内：{path}")
        return await run_disk(
            _edit_text, target, old_string, new_string, path
        )
    except FileNotFoundError:
        return ToolResult(False, f"文件不存在：{path}")
    except UnicodeDecodeError:
        return ToolResult(False, f"无法按 UTF-8 文本编辑：{path}")
    except (OSError, RuntimeError, ValueError) as exc:
        return ToolResult(
            False, f"编辑失败：{path}，原因：{exc}"
        )


EDIT = Tool(
    name="edit",
    description="在文件中把唯一的 old_string 替换成 new_string。old_string 必须与原文逐字一致。",
    parameters=SCHEMA,
    execute=execute,
)
