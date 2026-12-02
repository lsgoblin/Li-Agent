"""技能列表、快照缓存与补全数据；只读磁盘，不请求模型、不执行技能。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from rich.cells import cell_len

from coding_agent.core.skills import SkillCatalog, discover_skills, format_diagnostic


def clip(text: str, width: int) -> str:
    """按终端显示宽度截断，超出部分以省略号结尾。"""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    if width == 1:
        return "…"
    kept: list[str] = []
    used = 0
    for char in text:
        char_width = cell_len(char)
        if used + char_width > width - 1:
            break
        kept.append(char)
        used += char_width
    return "".join(kept) + "…"


def format_skill_list(catalog: SkillCatalog, width: int, *, workspace: str | None = None) -> list[str]:
    """生成技能列表的逐行文本，每行不超过给定宽度。"""
    visible = sum(1 for skill in catalog.skills if not skill.disable_model_invocation)
    hidden = len(catalog.skills) - visible
    mode = "开启" if catalog.commands else "关闭（/skill: 不可用）"
    lines = [f"技能 {len(catalog.skills)} 个（可见 {visible} / 隐藏 {hidden}）", f"显式调用：{mode}",
             f"快照指纹：{catalog.fingerprint()[:12]}"]
    if workspace:
        lines.append(f"工作区 {workspace}")
    if not catalog.skills:
        lines.append("未发现技能。")
        lines.append("检查技能来源与信任（/trust-skills）。")
        lines.append("--no-skills 会关闭自动发现。")
    for skill in catalog.skills:
        badge = "隐藏（仅显式）" if skill.disable_model_invocation else "可见"
        call = "可显式调用" if catalog.commands else "显式调用已关闭"
        lines.append(f"- {skill.name}")
        lines.append(f"  状态：{badge} · {call}")
        lines.append(f"  描述：{skill.description}")
        lines.append(f"  来源：{skill.source}  {skill.file_path.as_posix()}")
    if catalog.diagnostics:
        lines.append(f"诊断 {len(catalog.diagnostics)} 条")
        for diagnostic in catalog.diagnostics[:20]:
            lines.append(f"- {format_diagnostic(diagnostic)}")
        if len(catalog.diagnostics) > 20:
            lines.append(f"- …还有 {len(catalog.diagnostics) - 20} 条")
    return [clip(line, width) for line in lines]


def catalog_diff(previous: SkillCatalog, current: SkillCatalog) -> tuple[list[str], list[str], list[str]]:
    """比较两次快照：新增、移除、正文/来源变化。"""
    old = {skill.name: skill for skill in previous.skills}
    new = {skill.name: skill for skill in current.skills}
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    changed = sorted(name for name in old.keys() & new.keys()
                     if (old[name].fingerprint, old[name].source) != (new[name].fingerprint, new[name].source))
    return added, removed, changed


class SkillCache:
    """按工作区缓存发现结果；invalidate 后在下一次查看或补全时重扫。"""

    def __init__(self, config) -> None:
        self.config = config
        self.workspace: str | None = None
        self.catalog: SkillCatalog | None = None
        self.previous: SkillCatalog | None = None
        self.previous_workspace: str | None = None

    def _load(self, workspace: str) -> SkillCatalog:
        key = str(Path(workspace).resolve())
        if self.catalog is None or self.workspace != key:
            if self.catalog is not None and self.workspace == key:
                self.previous, self.previous_workspace = self.catalog, key
            elif self.workspace is not None and self.workspace != key:
                self.previous = self.previous_workspace = None
            self.catalog = discover_skills(replace(self.config, workspace=key))
            self.workspace = key
        return self.catalog

    def catalog_for(self, workspace: str) -> SkillCatalog:
        return self._load(workspace)

    def refresh(self, workspace: str) -> SkillCatalog:
        key = str(Path(workspace).resolve())
        if self.catalog is not None and self.workspace == key:
            self.previous, self.previous_workspace = self.catalog, key
        self.invalidate()
        return self._load(workspace)

    def reload(self, workspace: str) -> SkillCatalog:
        """重扫并换成新快照；扫描失败时抛出且保留上一份可用快照。"""
        key = str(Path(workspace).resolve())
        catalog = discover_skills(replace(self.config, workspace=key))
        if self.catalog is not None and self.workspace == key:
            self.previous, self.previous_workspace = self.catalog, key
        else:
            self.previous = self.previous_workspace = None
        self.catalog, self.workspace = catalog, key
        return catalog

    def invalidate(self) -> None:
        self.catalog = None
        self.workspace = None

    def rows(self, workspace: str) -> tuple[tuple[str, str, bool], ...]:
        """补全用数据；显式调用关闭时不公布名称。"""
        catalog = self._load(workspace)
        if not catalog.commands:
            return ()
        return tuple((skill.name, skill.description, skill.disable_model_invocation)
                     for skill in catalog.skills)
