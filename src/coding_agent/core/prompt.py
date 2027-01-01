"""兼容旧提示词入口，项目规则读取与提示词组装相互独立。"""

from pathlib import Path

from coding_agent.host.project_rules import RULE_NAMES, project_rules

__all__ = ["RULE_NAMES", "project_rules", "build_system_prompt", "build_prompt_sections"]


def build_system_prompt(
    workspace: Path, tool_names: list[str], bash_path: str | None, input_budget: int,
    skill_catalog=None,
) -> tuple[str, tuple[str, ...]]:
    sections, paths = build_prompt_sections(workspace, tool_names, bash_path, input_budget, skill_catalog)
    return "\n\n".join(text for _, text in sections), paths


def build_prompt_sections(
    workspace: Path, tool_names: list[str], bash_path: str | None, input_budget: int,
    skill_catalog=None,
) -> tuple[list[tuple[str, str]], tuple[str, ...]]:
    from ..prompts.builder import build_preview
    preview = build_preview(workspace, tool_names, bash_path, input_budget, skill_catalog)
    return list(preview.measurement), preview.paths
