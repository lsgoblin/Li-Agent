"""为当前工作区发现文本规则并组装编程助手提示。"""

from pathlib import Path
from platform import system

from .tools.bash import resolve_bash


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
    sections = [
        "你是终端编程助手。按用户要求完成任务，需要检查、修改或验证工作区时使用可用工具。"
        "遵守用户及项目规则指定的回复格式；精确输出要求只返回指定内容。"
        "未规定回复格式的开发任务，简要报告实际完成的修改、涉及的路径和已运行的验证。",
        f"工作区及命令初始目录：{workspace.as_posix()}",
        f"操作系统：{system()}",
        f"可用工具：{', '.join(tool_names)}",
    ]
    if "bash" in tool_names:
        try:
            shell = resolve_bash(bash_path).as_posix()
        except (OSError, ValueError, RuntimeError):
            sections.append("Bash 不可用。需要运行命令时，请用户检查 AGENT_BASH_PATH。")
        else:
            sections.append(
                f"命令解释器为 Bash（{shell}），请使用 Bash 语法。"
                "命令需要审批时，向用户报告并等待审批。"
                "Bash 参数为 command 和可选 timeout（秒，允许小数），省略时不设超时。"
                "结果只返回尾部最多 2000 行或 51200 字节，截断时按完整日志路径查看。"
            )
    if {"grep", "find", "ls"}.issubset(tool_names):
        sections.append("优先用 grep 搜索内容、find 查找文件、ls 浏览目录。")
    sections.append(
        "edit/write 的路径限于工作区；read 还可访问当前已授权技能的只读资源。项目规则用于指导当前任务，"
        "遵循用户要求和工具权限。规则冲突时，优先采用更接近工作区的规则。"
    )

    project_root = next(
        (directory for directory in (workspace, *workspace.parents) if (directory / ".git").exists()),
        workspace,
    )
    project_dirs = [workspace]
    while project_dirs[-1] != project_root:
        project_dirs.append(project_dirs[-1].parent)
    user_dir = (Path.home() / ".coding-agent").resolve()
    locations = [(user_dir, user_dir), *((directory, project_root) for directory in reversed(project_dirs))]

    prompt_sections = [("system", "\n\n".join(sections))]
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
                prompt_sections.append(("rules", f"## 规则文件 {candidate.as_posix()}\n{content}"))
            break
    if skill_catalog is not None and "read" in tool_names:
        from .skills import format_skills
        directory = format_skills(skill_catalog)
        if directory:
            prompt_sections.append(("skills", directory))
    return prompt_sections, tuple(loaded)
