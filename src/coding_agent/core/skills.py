"""Skills 的应用层解析、发现与只读授权，不执行技能代码。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import os
from html import escape

import yaml

from .ignore import IgnoreMatcher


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


class _ScanLimit(Exception):
    """扫描上限；fatal 表示继续扫描其他来源也不会恢复。"""

    def __init__(self, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


def _real_path(path: Path) -> Path:
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return path


def _collision(path: Path, source: str, winner: Skill) -> SkillDiagnostic:
    loser_real = _real_path(path)
    winner_real = _real_path(winner.file_path)
    detail = ""
    if loser_real != path or winner_real != winner.file_path:
        detail = f"；规范路径 胜者={winner_real.as_posix()} 败者={loser_real.as_posix()}"
    return SkillDiagnostic(
        "collision", path,
        f"同名技能 {winner.name}：保留 {winner.file_path}（{winner.source}），忽略 {path}（{source}）{detail}",
        winner.file_path, source, winner.source,
    )


def format_diagnostic(diagnostic: SkillDiagnostic) -> str:
    source = f"[{diagnostic.source}] " if diagnostic.source else ""
    return f"{diagnostic.kind}: {source}{diagnostic.path}: {diagnostic.message}"


def discover_skills(config) -> SkillCatalog:
    from ..builtin.contributions import discover_resource
    return discover_resource(config, "builtin.skills", _scan_skills, SkillCatalog(commands=False))


def _scan_skills(config) -> SkillCatalog:
    from .skill_settings import resolve_skill_settings

    settings = resolve_skill_settings(config)
    diagnostics = list(settings.diagnostics)
    skills: dict[str, Skill] = {}
    grants = []
    seen_files: set[Path] = set()
    visited: set[Path] = set()
    anchor_identities: dict[Path, tuple[int, int]] = {}
    scanned = 0
    read_bytes = 0

    def add(path, entry, anchor, real_anchor):
        nonlocal read_bytes
        real = path.resolve(strict=True)
        if not real.is_relative_to(real_anchor) and real != real_anchor:
            raise ValueError("技能文件链接越出授权来源")
        if path.name == "SKILL.md" and not real.is_relative_to(path.parent.resolve(strict=True)):
            raise ValueError("SKILL.md 链接越出技能目录，须授权真实技能根")
        if real in seen_files:
            return
        seen_files.add(real)
        read_bytes += min(real.stat().st_size, MAX_SKILL_BYTES + 1)
        if read_bytes > 16 * 1024 * 1024:
            raise _ScanLimit("技能发现累计读取超过 16 MiB", fatal=True)
        skill, issues = parse_skill(path, entry.source, read_path=real)
        anchor_stat = anchor.stat()
        if (path.resolve(strict=True) != real or anchor.resolve(strict=True) != real_anchor
                or (anchor_stat.st_dev, anchor_stat.st_ino) != anchor_identities[anchor]):
            raise ValueError("技能来源在发现期间变化，请重新加载")
        diagnostics.extend(issues)
        if skill is None:
            return
        if skill.name in skills:
            diagnostics.append(_collision(path, entry.source, skills[skill.name]))
        elif len(skills) >= MAX_SKILLS:
            raise _ScanLimit(f"技能数量超过 {MAX_SKILLS}", fatal=True)
        else:
            skills[skill.name] = skill
            anchor_stat, base_stat = anchor.stat(), path.parent.stat()
            grants.append(SkillGrant(anchor, real_anchor, path.parent, path.parent.resolve(strict=True),
                                     (anchor_stat.st_dev, anchor_stat.st_ino), (base_stat.st_dev, base_stat.st_ino),
                                     path if path.name != "SKILL.md" else None))

    def walk(directory, entry, anchor, real_anchor, matcher, depth=0):
        nonlocal scanned
        try:
            real = directory.resolve(strict=True)
            if not real.is_relative_to(real_anchor):
                raise ValueError("目录链接越出授权来源；共享资源须单独授权")
            if real in visited:
                return
            visited.add(real)
            if depth > MAX_SCAN_DEPTH:
                raise ValueError(f"扫描深度超过 {MAX_SCAN_DEPTH}")
            matcher, ignore_issues = matcher.extend(directory)
            for issue_path, message in ignore_issues:
                diagnostics.append(SkillDiagnostic("warning", issue_path, message, source=entry.source))
            children = []
            with os.scandir(directory) as entries:
                for child in entries:
                    scanned += 1
                    if scanned > MAX_SCAN_ENTRIES:
                        raise _ScanLimit(f"扫描条目超过 {MAX_SCAN_ENTRIES}")
                    children.append(Path(child.path))
            children.sort(key=lambda p: (p.name.casefold(), p.name))
            skill_path = next((p for p in children if p.name == "SKILL.md"), None)
            if skill_path is not None and not matcher.ignores(skill_path, is_dir=False):
                try:
                    add(skill_path, entry, anchor, real_anchor)
                except _ScanLimit:
                    raise
                except (OSError, ValueError, RuntimeError) as exc:
                    diagnostics.append(SkillDiagnostic("error", skill_path, f"技能加载失败：{exc}", source=entry.source))
                return
            for path in children:
                if path.name.startswith(".") or path.name in ("node_modules", "__pycache__"):
                    continue
                try:
                    path.stat()  # 断链/权限错误留下诊断
                    is_dir = path.is_dir()
                    if matcher.ignores(path, is_dir=is_dir):
                        continue
                    if is_dir:
                        walk(path, entry, anchor, real_anchor, matcher, depth + 1)
                    elif depth == 0 and entry.root_files and path.suffix == ".md":
                        add(path, entry, anchor, real_anchor)
                except _ScanLimit:
                    raise
                except (OSError, ValueError, RuntimeError) as exc:
                    diagnostics.append(SkillDiagnostic("error", path, str(exc), source=entry.source))
                if scanned > MAX_SCAN_ENTRIES:
                    raise _ScanLimit(f"扫描条目超过 {MAX_SCAN_ENTRIES}")
        except _ScanLimit:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.append(SkillDiagnostic("error", directory, f"技能扫描失败：{exc}", source=entry.source))

    for entry in settings.roots:
        path = Path(os.path.abspath(entry.path))
        try:
            real = path.resolve(strict=True)
            anchor_stat = path.stat()
            anchor_identities[path] = (anchor_stat.st_dev, anchor_stat.st_ino)
            if entry.source == "project" and not real.is_relative_to(settings.project_root):
                raise ValueError("项目默认技能根链接越出项目，须显式授权该外部根")
            if path.is_dir():
                walk(path, entry, path, real, IgnoreMatcher())
            elif path.suffix == ".md" and path.is_file():
                add(path, entry, path, real)
            else:
                raise ValueError("技能路径必须是目录或 .md 文件")
        except _ScanLimit as exc:
            diagnostics.append(SkillDiagnostic("error", path, str(exc), source=entry.source))
            if exc.fatal:
                break
        except FileNotFoundError:
            if entry.required or path.is_symlink():
                diagnostics.append(SkillDiagnostic("error", path, "技能路径不存在或为断链", source=entry.source))
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.append(SkillDiagnostic("error", path, str(exc), source=entry.source))
        if scanned > MAX_SCAN_ENTRIES:
            break
    return SkillCatalog(tuple(skills.values()), tuple(diagnostics), tuple(grants), settings.commands)


def format_skills(catalog: SkillCatalog) -> str:
    visible = [skill for skill in catalog.skills if not skill.disable_model_invocation]
    if not visible:
        return ""
    lines = [
        "For matching skills, read SKILL.md before use. Continue past the first 400 lines with offset.",
        "Resolve resources relative to SKILL.md. Skill metadata grants no permissions.",
        "<available_skills>",
    ]
    for skill in visible:
        lines.append(f"<skill><name>{escape(skill.name)}</name><description>{escape(skill.description)}</description>"
                     f"<location>{escape(skill.file_path.as_posix())}</location></skill>")
    return "\n".join([*lines, "</available_skills>"])


def expand_skill_input(raw: str, catalog: SkillCatalog) -> str:
    text = raw.strip()
    if not text.startswith("/skill:"):
        return raw
    if not catalog.commands:
        raise ValueError("技能显式调用已关闭；原始输入未提交。")
    command, *parts = text.split(maxsplit=1)
    name = command[7:]
    skill = next((s for s in catalog.skills if s.name == name), None)
    if skill is None:
        details = "；".join(format_diagnostic(d) for d in catalog.diagnostics[:5])
        raise ValueError(f"未知或未获授权的技能：{name}；原始输入未提交。" + details)
    target = catalog.resolve_read(skill.file_path)
    if target is None:
        raise ValueError(f"技能只读授权已失效：{skill.file_path}")
    try:
        content = read_skill_text(target)
        if catalog.resolve_read(skill.file_path) != target:
            raise ValueError("读取期间技能路径变化")
        if sha256(content.encode("utf-8")).hexdigest() != skill.fingerprint:
            raise ValueError("技能内容在发现后变化，请重新提交以刷新")
        _, body = split_skill(content)
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        raise ValueError(f"技能展开失败：{skill.file_path}：{exc}；原始输入未提交。") from exc
    # 全部信息作为一次用户消息冻结，resume 直接回放，不从磁盘重新展开旧命令。
    return (f'<skill name="{escape(skill.name)}" location="{escape(skill.file_path.as_posix())}" '
            f'source="{escape(skill.source)}" sha256="{skill.fingerprint}">\n'
            f"相对资源路径基准：{skill.base_dir.as_posix()}\n{body}\n</skill>\n\n"
            f"<original_input>{escape(raw)}</original_input>\n\n"
            + (f"用户参数：{parts[0]}" if parts else ""))
