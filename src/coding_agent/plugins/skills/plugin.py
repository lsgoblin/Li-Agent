"""Skill discovery, explicit invocations and the model-visible directory."""

from hashlib import sha256
from html import escape
import os
from pathlib import Path
from types import SimpleNamespace

import yaml

from . import parser as api
from coding_agent.plugins.skills.ignore import IgnoreMatcher
from coding_agent.host.skills import (
    MAX_SKILL_BYTES, MAX_SKILLS, MAX_SCAN_ENTRIES, MAX_SCAN_DEPTH,
    Skill, SkillCatalog, SkillDiagnostic, SkillGrant, format_diagnostic, split_skill,
)


def register(ctx):
    if ctx.resources is not None:
        ctx.resources.register(SimpleNamespace(discover=_scan_skills, expand=expand_skill_input, render=format_skills))
    if ctx.prompts is not None and (directory := format_skills(ctx.config["catalog"])):
        ctx.prompts.register("catalog", directory, order=210, category="skills", private=True, kind="fact")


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


def _scan_skills(config) -> SkillCatalog:
    from coding_agent.host.skill_settings import resolve_skill_settings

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
        skill, issues = api.parse_skill(path, entry.source, read_path=real)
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
        content = api.read_skill_text(target)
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
