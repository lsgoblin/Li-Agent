"""仅处理 Skills 的配置与项目资源信任。"""

from dataclasses import dataclass
from pathlib import Path
import json
import os

from coding_agent.config import Config
from .disk import staged_write
from .skills import SkillDiagnostic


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


def project_root(workspace: Path) -> Path:
    # 无 Git 仓库时只允许 cwd，不向文件系统根扫描其他项目。
    return next((p for p in (workspace, *workspace.parents) if (p / ".git").exists()), workspace)


def _settings(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            data = stream.read(65537)
    except FileNotFoundError:
        return {}
    if len(data) > 65536:
        raise ValueError(f"Skills 配置超过 64 KiB：{path}")
    try:
        value = json.loads(data.decode("utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("必须是 JSON 对象")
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
    except (UnicodeError, ValueError) as exc:
        raise ValueError(f"Skills 配置错误：{path}：{exc}") from exc


def resolve_skill_settings(config: Config) -> SkillSettings:
    workspace = Path(config.workspace).resolve(strict=True)
    root = project_root(workspace)
    user_dir = Path.home() / ".coding-agent"
    user = _settings(user_dir / "settings.json")
    trusted = config.trust_project_skills
    if trusted is None:
        trusted = any(v and Path(p).resolve() == root for p, v in user.get("trustedProjects", {}).items())
    diagnostics = []
    project = {}
    project_config = workspace / ".coding-agent/settings.json"
    if trusted:
        if not project_config.resolve().is_relative_to(root):
            raise ValueError(f"项目 Skills 配置越界：{project_config}")
        project = _settings(project_config)
        if "trustedProjects" in project:
            diagnostics.append(SkillDiagnostic("warning", project_config, "项目配置不能授予信任；忽略 trustedProjects"))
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
        if trusted:
            for directory in (workspace, *workspace.parents):
                roots.append(SkillRoot(directory / ".agents/skills", "project", False))
                if directory == root:
                    break
        # 本轮数组按项目覆盖用户；与 Pi 的覆盖/过滤表达式分开，未实现其包资源语法。
        if "skills" not in project:
            roots.extend(SkillRoot(user_dir / Path(p.strip()).expanduser(), "user-config", True, True)
                         for p in user.get("skills", []))
        roots.append(SkillRoot(user_dir / "skills", "user"))
        roots.append(SkillRoot(Path.home() / ".agents/skills", "user", False))
    allowed = []
    for entry in roots:
        if not trusted and entry.path.resolve().is_relative_to(root):
            diagnostics.append(SkillDiagnostic("warning", entry.path, "未信任项目内的显式技能路径也不可加载"))
        else:
            allowed.append(entry)
    return SkillSettings(tuple(allowed), root, trusted, commands, tuple(diagnostics))


def remember_project_trust(workspace: Path, allowed: bool) -> Path:
    workspace = workspace.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("工作区必须是现有目录。")
    root = project_root(workspace)
    path = Path.home() / ".coding-agent/settings.json"
    settings = _settings(path)
    settings.setdefault("trustedProjects", {})[str(root)] = allowed
    path.parent.mkdir(parents=True, exist_ok=True)
    with staged_write(path, (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8")) as temporary:
        os.replace(temporary, path)
    return root
