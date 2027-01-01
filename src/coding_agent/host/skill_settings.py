"""处理 Skills 配置及持久化的项目信任决定。"""

from dataclasses import dataclass
from pathlib import Path
import json
import os

from coding_agent.host.config import (
    Config, PROJECT_EXTENSION_TRUST, PROJECT_RESOURCE_TRUST, project_extension_decisions,
    project_resource_decisions, project_resource_trust, project_root, read_settings,
)
from coding_agent.host.disk import exclusive_file_lock, staged_write
from coding_agent.host.packages import resource_dirs
from coding_agent.host.skills import SkillDiagnostic


@dataclass(frozen=True)
class SkillRoot:
    path: Path
    source: str
    root_files: bool = True
    required: bool = False


@dataclass(frozen=True)
class SkillSettings:
    roots: tuple[SkillRoot, ...]
    project_root: Path
    trusted: bool
    commands: bool
    diagnostics: tuple[SkillDiagnostic, ...]


def _settings(path: Path) -> dict:
    try:
        value = read_settings(path)
        for key in ("noSkills", "enableSkillCommands"):
            if key in value and type(value[key]) is not bool:
                raise ValueError(f"{key} 必须是布尔值")
        if "skills" in value and (not isinstance(value["skills"], list)
                or any(not isinstance(p, str) or not p.strip() for p in value["skills"])):
            raise ValueError("skills 必须是非空路径字符串数组")
        if "trustedProjects" in value and (not isinstance(value["trustedProjects"], dict)
                or any(not isinstance(p, str) or not Path(p).is_absolute() or type(v) is not bool
                       for p, v in value["trustedProjects"].items())):
            raise ValueError("trustedProjects 必须是绝对项目根到布尔值的映射")
        return value
    except ValueError as exc:
        raise ValueError(f"Skills 配置错误：{path}：{exc}") from exc


def resolve_skill_settings(config: Config) -> SkillSettings:
    workspace = Path(config.workspace).resolve(strict=True)
    root = project_root(workspace)
    user_dir = Path.home() / ".coding-agent"
    user = _settings(user_dir / "settings.json")
    resources = project_resource_trust(root, user, config.trust_project_resources)
    trusted = False if config.trust_project_resources is False else config.trust_project_skills
    if trusted is None:
        trusted = resources
    if trusted is None:
        trusted = any(v and Path(p).resolve() == root for p, v in user.get("trustedProjects", {}).items())
    diagnostics = []
    project = {}
    project_config = workspace / ".coding-agent/settings.json"
    if trusted:
        if not project_config.resolve().is_relative_to(root):
            raise ValueError(f"项目 Skills 配置越界：{project_config}")
        project = _settings(project_config)
        if "trustedProjects" in project or PROJECT_RESOURCE_TRUST in project:
            diagnostics.append(SkillDiagnostic("warning", project_config, "项目配置不能授予信任；忽略项目信任字段"))
    elif (project_config.exists() or (workspace / ".coding-agent/skills").exists()
          or any((p / ".agents/skills").exists() for p in (workspace, *workspace.parents)
                 if p == root or p.is_relative_to(root))):
        diagnostics.append(SkillDiagnostic("info", root, "项目技能未获信任，未读取项目 Skills 配置或内容；可使用 --trust-project-skills"))
    merged = {**user, **project}
    disabled = config.no_skills if config.no_skills is not None else merged.get("noSkills", False)
    commands = config.enable_skill_commands if config.enable_skill_commands is not None else merged.get("enableSkillCommands", True)
    roots = []
    # Pi 的应用调用链为 CLI → project local/auto → user local/auto；先发现者保留。
    for raw in config.skill_paths:
        roots.append(SkillRoot(workspace / Path(raw.strip()).expanduser(), "cli", True, True))
    if not disabled:
        if "skills" in project:
            roots.extend(SkillRoot(project_config.parent / Path(p.strip()).expanduser(), "project-config", True, True)
                         for p in project["skills"])
        if trusted:
            roots.append(SkillRoot(workspace / ".coding-agent/skills", "project"))
            for directory in (workspace, *workspace.parents):
                roots.append(SkillRoot(directory / ".agents/skills", "project", False))
                if directory == root:
                    break
            # 本地来源先于包资源，同名时本地技能保留；项目包仅随项目信任加载。
            roots.extend(SkillRoot(directory, "project-package")
                         for directory in resource_dirs(root / ".coding-agent/packages", "skills"))
        # 本轮数组按项目覆盖用户；与 Pi 的覆盖/过滤表达式分开，未实现其包资源语法。
        if "skills" not in project:
            roots.extend(SkillRoot(user_dir / Path(p.strip()).expanduser(), "user-config", True, True)
                         for p in user.get("skills", []))
        roots.append(SkillRoot(user_dir / "skills", "user"))
        roots.append(SkillRoot(Path.home() / ".agents/skills", "user", False))
        roots.extend(SkillRoot(directory, "package")
                     for directory in resource_dirs(user_dir / "packages", "skills"))
    allowed = []
    for entry in roots:
        if not trusted and entry.path.resolve().is_relative_to(root):
            diagnostics.append(SkillDiagnostic("warning", entry.path, "未信任项目内的显式技能路径也不可加载"))
        else:
            allowed.append(entry)
    return SkillSettings(tuple(allowed), root, trusted, commands, tuple(diagnostics))


def remember_project_trust(workspace: Path, allowed: bool, *, resources: bool = False,
                           extensions: bool = False) -> Path:
    workspace = workspace.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("工作区必须是现有目录。")
    root = project_root(workspace)
    path = Path.home() / ".coding-agent/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    if not lock.resolve().is_relative_to(path.parent.resolve()):
        raise ValueError("用户设置锁路径超出配置目录。")
    with exclusive_file_lock(lock, "用户设置正在被另一个进程更新，请重试。"):
        strict = resources or extensions
        settings = read_settings(path) if strict else _settings(path)
        if extensions:
            key = PROJECT_EXTENSION_TRUST
            decisions = project_extension_decisions(settings)
        elif resources:
            key = PROJECT_RESOURCE_TRUST
            decisions = project_resource_decisions(settings)
        else:
            key = "trustedProjects"
            decisions = settings.get(key, {})
        settings[key] = {name: value for name, value in decisions.items() if Path(name).resolve() != root}
        settings[key][str(root)] = allowed
        content = (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with staged_write(path, content) as temporary:
            os.replace(temporary, path)
    return root
