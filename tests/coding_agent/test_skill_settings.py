from dataclasses import replace
from pathlib import Path
import json

import pytest

from coding_agent.host.config import Config
from coding_agent.core.skill_settings import resolve_skill_settings, remember_project_trust


@pytest.fixture
def setup(tmp_path, monkeypatch):
    home = tmp_path / "用户 空间"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "项目"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="test", workspace=str(workspace))
    return home, workspace, config


def settings(directory, value):
    path = directory / ".coding-agent/settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_trust_cannot_be_self_granted_and_workspace_changes(setup):
    home, workspace, config = setup
    settings(workspace, {"trustedProjects": {str(workspace): True}, "skills": ["bad"]})
    assert not resolve_skill_settings(config).trusted
    remember_project_trust(workspace, True)
    allowed = resolve_skill_settings(config)
    assert allowed.trusted and any("不能授予信任" in d.message for d in allowed.diagnostics)
    assert not resolve_skill_settings(replace(config, trust_project_skills=False)).trusted
    other = workspace.parent / "other"
    other.mkdir()
    assert not resolve_skill_settings(replace(config, workspace=str(other))).trusted
    remember_project_trust(workspace, False)
    assert not resolve_skill_settings(config).trusted


def test_precedence_and_relative_paths(setup):
    home, workspace, config = setup
    settings(home, {"skills": ["用户技能"], "enableSkillCommands": False})
    settings(workspace, {"skills": ["项目技能"], "noSkills": True})
    trusted = replace(config, trust_project_skills=True, skill_paths=("额外技能", "额外技能"))
    result = resolve_skill_settings(trusted)
    assert [r.path for r in result.roots] == [workspace / "额外技能"] * 2
    assert not result.commands
    result = resolve_skill_settings(replace(trusted, no_skills=False, enable_skill_commands=True))
    assert result.commands and result.roots[2].path == workspace / ".coding-agent/项目技能"
    assert all(r.path != home / ".coding-agent/用户技能" for r in result.roots)
    assert not resolve_skill_settings(replace(config, no_skills=True, skill_paths=("local",))).roots


@pytest.mark.parametrize("value", [[], {"skills": "x"}, {"skills": [0]}, {"noSkills": "false"}, {"enableSkillCommands": 1}, {"trustedProjects": {"relative": True}}])
def test_bad_config(setup, value):
    home, _, config = setup
    settings(home, value)
    with pytest.raises(ValueError, match="Skills 配置错误"):
        resolve_skill_settings(config)


def test_untrusted_does_not_read_project_config(setup):
    _, workspace, config = setup
    settings(workspace, [])
    assert not resolve_skill_settings(config).trusted
    with pytest.raises(ValueError):
        resolve_skill_settings(replace(config, trust_project_skills=True))


def test_no_git_ancestor_boundary_and_git_root(setup):
    home, workspace, config = setup
    nested = workspace / "nested"
    nested.mkdir()
    result = resolve_skill_settings(replace(config, workspace=str(nested), trust_project_skills=True))
    assert result.project_root == workspace
    assert workspace / ".agents/skills" in [r.path for r in result.roots]
    plain = home / "plain"
    plain.mkdir()
    result = resolve_skill_settings(replace(config, workspace=str(plain), trust_project_skills=True))
    assert result.project_root == plain
    assert home / ".agents/skills" in [r.path for r in result.roots]  # 仅用户默认来源
