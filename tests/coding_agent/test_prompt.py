"""项目规则发现的作用域、优先级和读取上限。"""

import pytest

from coding_agent.core.prompt import build_system_prompt


def test_project_rules_are_ordered_and_stop_at_repo_root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: home)
    repo = tmp_path / "repo"
    workspace = repo / "sub"
    for directory in (home / ".coding-agent", repo / ".git", workspace):
        directory.mkdir(parents=True)

    user_rule = home / ".coding-agent" / "AGENTS.md"
    project_rule = repo / "AGENTS.md"
    local_rule = workspace / ".AGENTS.md"
    for path, text in (
        (user_rule, "用户规则"), (project_rule, "仓库规则"), (local_rule, "子目录规则"),
        (tmp_path / "AGENTS.md", "仓库外"), (workspace / "CLAUDE.md", "低优先级"),
    ):
        path.write_text(text, encoding="utf-8")

    prompt, paths = build_system_prompt(workspace, ["read", "bash"], str(tmp_path / "missing"), 4096)
    assert paths == tuple(path.as_posix() for path in (user_rule, project_rule, local_rule))
    assert prompt.index("用户规则") < prompt.index("仓库规则") < prompt.index("子目录规则")
    assert "仓库外" not in prompt and "低优先级" not in prompt
    assert "Bash 不可用" in prompt and workspace.as_posix() in prompt


def test_project_rules_report_oversized_file(tmp_path, monkeypatch):
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "home")
    (tmp_path / "AGENTS.md").write_bytes(b"x" * 100)
    with pytest.raises(ValueError, match="项目规则超过输入预算.*AGENTS.md"):
        build_system_prompt(tmp_path, ["read"], None, 99)
