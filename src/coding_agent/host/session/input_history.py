"""识别已冻结的技能展开消息，并提供人类可读视图；不改写历史正文。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape

FILE_START = "<workspace_files>\n"
FILE_END = "\n</workspace_files>\n\n"


def without_workspace_files(content: str) -> str:
    if content.startswith(FILE_START):
        _, separator, original = content.partition(FILE_END)
        if separator:
            return original
    return content


_HEADER = re.compile(
    r'^<skill name="([^"]*)" location="([^"]*)" source="([^"]*)" sha256="([0-9a-f]{64})">\n'
    r"相对资源路径基准：([^\n]*)\n"
)
_SEPARATOR = "\n</skill>\n\n<original_input>"
_ORIGINAL_END = "</original_input>"
_ARGUMENTS = "\n\n用户参数："


@dataclass(frozen=True)
class SkillExpansion:
    name: str
    location: str
    source: str
    sha256: str
    base: str
    body: str
    original_input: str
    arguments: str


def parse_skill_message(content, *, workspace_files=False) -> SkillExpansion | None:
    """解析显式调用保存的展开消息；不是该格式时返回 None。"""
    if not isinstance(content, str):
        return None
    if workspace_files:
        content = without_workspace_files(content)
    match = _HEADER.match(content)
    if match is None:
        return None
    start = match.end()
    separator = content.find(_SEPARATOR, start)
    if separator < 0:
        return None
    end = content.find(_ORIGINAL_END, separator)
    if end < 0:
        return None
    body = content[start:separator]
    original = unescape(content[separator + len(_SEPARATOR):end])
    rest = content[end + len(_ORIGINAL_END):]
    arguments = rest[len(_ARGUMENTS):] if rest.startswith(_ARGUMENTS) else ""
    return SkillExpansion(
        name=unescape(match.group(1)),
        location=unescape(match.group(2)),
        source=unescape(match.group(3)),
        sha256=match.group(4),
        base=match.group(5),
        body=body,
        original_input=original,
        arguments=arguments,
    )


def display_text(content, *, workspace_files=False) -> str:
    """普通显示与编辑使用原始输入。"""
    if workspace_files and isinstance(content, str):
        content = without_workspace_files(content)
    expansion = parse_skill_message(content)
    return expansion.original_input if expansion is not None else content


def display_user_message(message) -> str:
    return display_text(message["content"], workspace_files=message.get("workspace_files") is True)


def display_meta(expansion: SkillExpansion) -> str:
    return f"技能 {expansion.name} · 来源 {expansion.source} · sha256={expansion.sha256[:12]}"
