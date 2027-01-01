"""按工作区边界读取用户和项目指令，供提示词构建器使用。"""

from pathlib import Path

RULE_NAMES = ("AGENTS.md", "AGENTS.MD", ".AGENTS.md", "CLAUDE.md", "CLAUDE.MD")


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
