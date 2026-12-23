"""为当前工作区发现文本规则并组装编程 Agent 提示。"""

from pathlib import Path


RULE_NAMES = ("AGENTS.md", "AGENTS.MD", ".AGENTS.md", "CLAUDE.md", "CLAUDE.MD")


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


def project_rules(workspace: Path, input_budget: int):
    project_root = next(
        (directory for directory in (workspace, *workspace.parents) if (directory / ".git").exists()),
        workspace,
    )
    project_dirs = [workspace]
    while project_dirs[-1] != project_root:
        project_dirs.append(project_dirs[-1].parent)
    user_dir = (Path.home() / ".coding-agent").resolve()
    locations = [(user_dir, user_dir), *((directory, project_root) for directory in reversed(project_dirs))]

    prompt_sections = []
    loaded: list[str] = []
    seen: set[Path] = set()
    remaining = input_budget
    for directory, boundary in locations:
        for name in RULE_NAMES:
            candidate = directory / name
            path = candidate.resolve()
            if not path.is_relative_to(boundary) or not path.is_file():
                continue
            if path not in seen:
                with path.open("rb") as file:
                    data = file.read(remaining + 1)
                if len(data) > remaining:
                    raise ValueError(f"项目规则超过输入预算：{candidate}")
                try:
                    content = data.decode("utf-8-sig")
                except UnicodeDecodeError as exc:
                    raise ValueError(f"项目规则必须是 UTF-8 文本：{candidate}") from exc
                remaining -= len(data)
                seen.add(path)
                loaded.append(candidate.as_posix())
                prompt_sections.append(f"## Project rules {candidate.as_posix()}\n{content}")
            break
    return prompt_sections, tuple(loaded)
