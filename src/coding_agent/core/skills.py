"""Skills 的应用层解析、发现与只读授权，不执行技能代码。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import os

import yaml



MAX_SKILL_BYTES = 256 * 1024
MAX_METADATA_BYTES = 32 * 1024
MAX_SCAN_ENTRIES = 10000
MAX_SKILLS = 512
MAX_SCAN_DEPTH = 32


@dataclass(frozen=True)
class SkillDiagnostic:
    kind: str
    path: Path
    message: str
    winner_path: Path | None = None
    source: str | None = None
    winner_source: str | None = None


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    file_path: Path
    base_dir: Path
    source: str
    disable_model_invocation: bool
    fingerprint: str


def read_skill_text(path: Path) -> str:
    with path.open("rb") as stream:
        data = stream.read(MAX_SKILL_BYTES + 1)
    if len(data) > MAX_SKILL_BYTES:
        raise ValueError(f"技能文件超过 {MAX_SKILL_BYTES} 字节：{path}")
    content = data.decode("utf-8-sig")
    if "\x00" in content:
        raise ValueError(f"技能必须是 UTF-8 文本：{path}")
    return content


def split_skill(content: str) -> tuple[dict, str]:
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, content
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("frontmatter 缺少结束分隔线")
    metadata = "".join(lines[1:end])
    if len(metadata.encode("utf-8")) > MAX_METADATA_BYTES:
        raise ValueError(f"frontmatter 超过 {MAX_METADATA_BYTES} 字节")
    parsed = yaml.safe_load(metadata)
    if parsed is None:
        parsed = {}
    if not isinstance(parsed, dict):
        raise ValueError("frontmatter 必须是 YAML 映射")
    return parsed, "".join(lines[end + 1:]).strip()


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


@dataclass(frozen=True)
class SkillGrant:
    anchor: Path
    real_anchor: Path
    base: Path
    real_base: Path
    anchor_identity: tuple[int, int]
    base_identity: tuple[int, int]
    file_only: Path | None = None

    def resolve(self, path: Path) -> Path | None:
        # 保留扫描时的入口与真实路径，防止授权后目录/联接被替换。
        if self.anchor.resolve(strict=True) != self.real_anchor or self.base.resolve(strict=True) != self.real_base:
            return None
        anchor_stat, base_stat = self.anchor.stat(), self.base.stat()
        if ((anchor_stat.st_dev, anchor_stat.st_ino) != self.anchor_identity
                or (base_stat.st_dev, base_stat.st_ino) != self.base_identity):
            return None
        lexical = Path(os.path.abspath(path))
        real = lexical.resolve(strict=True)
        if self.file_only is not None:
            return real if lexical == self.file_only and real == self.file_only.resolve(strict=True) else None
        if lexical.is_relative_to(self.base) and real.is_relative_to(self.real_base):
            return real
        return None


@dataclass(frozen=True)
class SkillCatalog:
    skills: tuple[Skill, ...] = ()
    diagnostics: tuple[SkillDiagnostic, ...] = ()
    grants: tuple[SkillGrant, ...] = ()
    commands: bool = True

    def fingerprint(self) -> str:
        """技能表内容指纹；用于核对列表与刷新是否指向同一快照。"""
        material = "\n".join(f"{skill.name}\0{skill.source}\0{skill.fingerprint}"
                             for skill in sorted(self.skills, key=lambda item: item.name))
        return sha256(material.encode("utf-8")).hexdigest()

    def resolve_read(self, path: Path) -> Path | None:
        for grant in self.grants:
            try:
                resolved = grant.resolve(path)
                if resolved is not None:
                    return resolved
            except (OSError, ValueError, RuntimeError):
                continue
        return None


def format_diagnostic(diagnostic: SkillDiagnostic) -> str:
    source = f"[{diagnostic.source}] " if diagnostic.source else ""
    return f"{diagnostic.kind}: {source}{diagnostic.path}: {diagnostic.message}"


def discover_skills(config) -> SkillCatalog:
    from coding_agent.plugin_runtime.interfaces import interface
    from coding_agent.host.policy import selected

    if not selected(config, "builtin.skills"):
        return SkillCatalog(commands=False)
    return interface("builtin.skills").discover(config)


def format_skills(catalog: SkillCatalog) -> str:
    from coding_agent.plugin_runtime.interfaces import interface
    return interface("builtin.skills").render(catalog) if catalog.skills else ""


def expand_skill_input(raw: str, catalog: SkillCatalog) -> str:
    from coding_agent.plugin_runtime.interfaces import interface
    if not raw.strip().startswith("/skill:"):
        return raw
    if not catalog.commands:
        raise ValueError("技能显式调用已关闭；原始输入未提交。")
    return interface("builtin.skills").expand(raw, catalog)
