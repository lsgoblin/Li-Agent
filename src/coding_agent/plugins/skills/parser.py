"""Parse bounded skill sources after the host validates the allowed root."""

import re
from hashlib import sha256
from pathlib import Path

import yaml

from coding_agent.host.skills import (
    MAX_SKILL_BYTES,
    Skill,
    SkillDiagnostic,
    split_skill,
)


def read_skill_text(path: Path) -> str:
    with path.open("rb") as stream:
        data = stream.read(MAX_SKILL_BYTES + 1)
    if len(data) > MAX_SKILL_BYTES:
        raise ValueError(f"技能文件超过 {MAX_SKILL_BYTES} 字节：{path}")
    content = data.decode("utf-8-sig")
    if "\x00" in content:
        raise ValueError(f"技能必须是 UTF-8 文本：{path}")
    return content


def parse_skill(path: Path, source: str, *, read_path: Path | None = None) -> tuple[Skill | None, list[SkillDiagnostic]]:
    diagnostics: list[SkillDiagnostic] = []
    try:
        content = read_skill_text(read_path or path)
        metadata, _ = split_skill(content)
        for key, expected in (("name", str), ("description", str), ("disable-model-invocation", bool)):
            if key in metadata and type(metadata[key]) is not expected:
                raise ValueError(f"{key} 类型必须是 {expected.__name__}")
        name = metadata.get("name") or path.parent.name
        description = metadata.get("description", "")
        if not description.strip():
            raise ValueError("description 缺失或为空，不加载此技能")
        if (len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)):
            diagnostics.append(SkillDiagnostic("warning", path, "name 不符合 1～64 字符的小写字母/数字/单连字符规范；保留原名", source=source))
        if len(description) > 1024:
            diagnostics.append(SkillDiagnostic("warning", path, "description 超过 1024 字符；保留原文", source=source))
        return Skill(name, description, path, path.parent, source,
                     metadata.get("disable-model-invocation", False),
                     sha256(content.encode("utf-8")).hexdigest()), diagnostics
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        diagnostics.append(SkillDiagnostic("error", path, f"技能读取/解析失败：{exc}", source=source))
        return None, diagnostics
