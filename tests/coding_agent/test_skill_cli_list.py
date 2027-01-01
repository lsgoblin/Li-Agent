from dataclasses import replace
from pathlib import Path

import pytest
from prompt_toolkit.document import Document
from rich.cells import cell_len

from coding_agent.plugins.entry import terminal as chat_module
from coding_agent.plugins.entry.terminal import COMMANDS, CommandCompleter
from coding_agent.plugins.entry.skill_view import SkillCache, format_skill_list
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from coding_agent.host.skills import Skill, SkillCatalog, SkillDiagnostic, discover_skills
from tests.coding_agent.test_chat import script_input
from tests.coding_agent.test_skills import skill_file


def make_skill(name, description, path="C:/skills", source="user", hidden=False):
    return Skill(name, description, Path(f"{path}/{name}/SKILL.md"), Path(f"{path}/{name}"),
                 source, hidden, "a" * 64)


def make_catalog(*skills, diagnostics=(), commands=True):
    return SkillCatalog(tuple(skills), tuple(diagnostics), (), commands)


@pytest.fixture
def environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="test",
                    workspace=str(work), session_dir=str(tmp_path / "sessions"),
                    trust_project_skills=True)
    return home, work, config


def write_skill(root, name="receipt", *, hidden=False, description="生成收据"):
    header = "---\n" + f"name: {name}\ndescription: {description}\n" + (
        "disable-model-invocation: true\n" if hidden else "") + "---\n"
    return skill_file(root, header + "body", name)


def test_skill_list_fits_40_and_80_columns():
    long_name = "long-skill-name-with-many-words"
    catalog = make_catalog(
        make_skill("receipt", "生成收据并列出条目，描述较长时不能压坏窄屏布局", "C:/very/long/path/for/skills"),
        make_skill("hidden-one", "隐藏技能", hidden=True),
        make_skill(long_name, "很长的描述" * 10),
    )
    for width in (40, 80):
        lines = format_skill_list(catalog, width, workspace="C:/very/long/workspace/path")
        assert lines
        assert all(cell_len(line) <= width for line in lines)
        joined = "\n".join(lines)
        assert "技能 3 个（可见 2 / 隐藏 1）" in joined
        assert "显式调用：开启" in joined
        assert "隐藏（仅显式）" in joined
        assert "可显式调用" in joined
    wide = "\n".join(format_skill_list(catalog, 80, workspace="C:/very/long/workspace/path"))
    assert "receipt" in wide and "C:/very/long/path/for/skills" in wide


def test_skill_list_shows_closed_commands_and_diagnostics():
    diagnostic = SkillDiagnostic("collision", Path("C:/skills/b/SKILL.md"),
                                 "同名技能 receipt：保留 C:/skills/a/SKILL.md，忽略 C:/skills/b/SKILL.md",
                                 winner_path=Path("C:/skills/a/SKILL.md"), source="project",
                                 winner_source="user")
    catalog = make_catalog(make_skill("receipt", "生成收据"), diagnostics=(diagnostic,), commands=False)
    lines = format_skill_list(catalog, 200)
    joined = "\n".join(lines)
    assert "显式调用：关闭（/skill: 不可用）" in joined
    assert "显式调用已关闭" in joined
    assert "诊断 1 条" in joined and "同名技能 receipt" in joined and "C:/skills/a/SKILL.md" in joined


def test_skill_list_empty_state_is_actionable():
    lines = format_skill_list(make_catalog(), 80)
    joined = "\n".join(lines)
    assert "未发现技能。" in joined
    assert "trust-skills" in joined and "--no-skills" in joined
    assert all(cell_len(line) <= 80 for line in lines)
    assert all(cell_len(line) <= 40 for line in format_skill_list(make_catalog(), 40))


def test_skill_completion_lists_names_and_marks_hidden():
    rows = (("receipt", "生成收据", False), ("hidden-one", "隐藏技能", True), ("report", "报告", False))
    completer = CommandCompleter(skills=lambda: rows)
    completions = list(completer.get_completions(Document("/skill:re"), None))
    assert [item.text for item in completions] == ["receipt", "report"]
    assert all(item.start_position == -2 for item in completions)
    hidden = list(completer.get_completions(Document("/skill:hid"), None))
    assert hidden[0].text == "hidden-one"
    assert "隐藏" in hidden[0].display_meta_text


def test_skill_completion_stops_after_arguments_and_when_closed():
    rows = (("receipt", "生成收据", False),)
    completer = CommandCompleter(skills=lambda: rows)
    assert list(completer.get_completions(Document("/skill:receipt 参数"), None)) == []
    assert list(completer.get_completions(Document("/skill:"), None))[0].text == "receipt"
    closed = CommandCompleter(skills=lambda: ())
    assert list(closed.get_completions(Document("/skill:"), None)) == []
    assert "/skills" in COMMANDS and "/skills" in [item.text for item in
        closed.get_completions(Document("/skill"), None)]


def test_skill_cache_uses_snapshot_until_refreshed(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write_skill(root)
    cache = SkillCache(config)
    assert [row[0] for row in cache.rows(str(work))] == ["receipt"]
    write_skill(root, "later")
    # 缓存快照不随磁盘变化自动更新，避免一次查看产生多次扫描。
    assert [row[0] for row in cache.rows(str(work))] == ["receipt"]
    assert [row[0] for row in cache.rows(str(work))] == ["receipt"]
    refreshed = cache.refresh(str(work))
    assert [skill.name for skill in refreshed.skills] == ["later", "receipt"]
    assert [row[0] for row in cache.rows(str(work))] == ["later", "receipt"]


def test_skill_cache_hides_names_when_commands_disabled(environment):
    home, work, config = environment
    write_skill(work / ".coding-agent/skills")
    cache = SkillCache(replace(config, enable_skill_commands=False))
    assert cache.rows(str(work)) == ()
    assert cache.catalog_for(str(work)).commands is False


async def test_chat_skills_command_lists_without_session(environment, monkeypatch, capsys):
    home, work, config = environment
    write_skill(work / ".coding-agent/skills")
    script_input(monkeypatch, "/skills", "/skills refresh", "/exit")
    await chat_module.chat(config)
    output = capsys.readouterr().out
    assert "技能 1 个（可见 1 / 隐藏 0）" in output
    assert "receipt" in output and "生成收据" in output
    assert "不请求模型" in output
    assert SessionStore(config.session_dir).list_sessions() == []


async def test_chat_unknown_skill_reports_and_creates_no_session(environment, monkeypatch, capsys):
    home, work, config = environment

    class Script:
        messages = iter(("/skill:missing", "/exit"))

        async def prompt_async(self, default=None):
            return next(Script.messages)

    monkeypatch.setattr(chat_module, "new_prompt", Script)
    await chat_module.chat(config)
    output = capsys.readouterr().out
    assert "未知或未获授权的技能：missing" in output
    assert SessionStore(config.session_dir).list_sessions() == []


async def test_chat_skill_error_keeps_draft(environment, monkeypatch):
    home, work, config = environment
    captured = {}

    class Script:
        calls = 0

        async def prompt_async(self, default=None):
            Script.calls += 1
            if Script.calls == 1:
                return "/skill:missing"
            captured["default"] = default
            return "/exit"

    monkeypatch.setattr(chat_module, "new_prompt", Script)
    await chat_module.chat(config)
    assert captured["default"] == "/skill:missing"
