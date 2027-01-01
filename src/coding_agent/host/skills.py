"""技能来源的只读授权、共享元数据和调用边界。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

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
    from coding_agent.host.policy import selected
    from coding_agent.plugin_runtime.interfaces import interface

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
