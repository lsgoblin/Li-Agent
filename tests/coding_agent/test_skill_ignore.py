from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.host.skills import discover_skills
from tests.coding_agent.test_skills import skill_file


@pytest.fixture
def environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home, work, Config(api_key="unused", base_url="http://127.0.0.1:1", model="test",
                              workspace=str(work), trust_project_skills=True)


def write(skill_dir, name=None):
    name = name or skill_dir.name
    return skill_file(skill_dir.parent, f"---\nname: {name}\ndescription: useful\n---\nbody", skill_dir.name)


def names(catalog):
    return [skill.name for skill in catalog.skills]


def test_ignore_files_and_nested_scope(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "keep")
    write(root / "drop")
    write(root / "nested" / "keep2")
    write(root / "nested" / "drop2")
    (root / ".gitignore").write_text("drop/\n", encoding="utf-8")
    (root / "nested" / ".gitignore").write_text("*.md\n!keep2/SKILL.md\n", encoding="utf-8")

    assert names(discover_skills(config)) == ["keep", "keep2"]


def test_ignore_file_kinds_and_last_match(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "alpha")
    write(root / "beta")
    (root / ".gitignore").write_text("alpha/\n", encoding="utf-8")
    (root / ".ignore").write_text("!alpha/\n", encoding="utf-8")
    (root / ".fdignore").write_text("beta/\n", encoding="utf-8")

    assert names(discover_skills(config)) == ["alpha"]


def test_anchored_and_unanchored_patterns(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "top")
    write(root / "sub" / "top")
    write(root / "sub" / "any")
    write(root / "any")
    (root / ".gitignore").write_text("/top/\nany/\n", encoding="utf-8")

    assert names(discover_skills(config)) == ["top"]


def test_directory_only_does_not_match_file(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "ignored")
    (root / "ignored.md").write_text("---\nname: kept\ndescription: useful\n---", encoding="utf-8")
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")

    assert names(discover_skills(config)) == ["kept"]


def test_ignored_skill_md_falls_back_to_nested(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "bad", "bad")
    write(root / "bad" / "child", "child")
    (root / "bad" / ".gitignore").write_text("/SKILL.md\n", encoding="utf-8")

    assert names(discover_skills(config)) == ["child"]


def test_negation_cannot_reinclude_inside_ignored_directory(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "drop" / "keep")
    (root / ".gitignore").write_text("drop/\n!drop/keep/\n", encoding="utf-8")

    assert not discover_skills(config).skills


def test_bad_skill_does_not_abort_siblings(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "good")
    (root / "bad" / "SKILL.md").parent.mkdir(parents=True)
    (root / "bad" / "SKILL.md").write_text("---\nname: bad\n---\nno description", encoding="utf-8")

    catalog = discover_skills(config)
    assert names(catalog) == ["good"]
    assert any("description" in diagnostic.message for diagnostic in catalog.diagnostics)


def test_unexpected_skill_error_is_isolated(environment, monkeypatch):
    from coding_agent.plugins.skills import parser as skills

    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "good")
    write(root / "bad", "bad")
    original = skills.parse_skill

    def flaky(path, source, **kwargs):
        if path.parent.name == "bad":
            raise RuntimeError("fixture boom")
        return original(path, source, **kwargs)

    monkeypatch.setattr(skills, "parse_skill", flaky)
    catalog = discover_skills(config)
    assert names(catalog) == ["good"]
    assert any("fixture boom" in diagnostic.message for diagnostic in catalog.diagnostics)


def test_collision_reports_winner_and_loser(environment):
    home, work, config = environment
    project = write(work / ".coding-agent/skills", "same")
    extra = write(home / "extra", "same")
    catalog = discover_skills(replace(config, skill_paths=(str(extra),)))
    collisions = [diagnostic for diagnostic in catalog.diagnostics if diagnostic.kind == "collision"]

    assert len(collisions) == 1
    collision = collisions[0]
    assert collision.winner_path == extra and collision.path == project
    assert collision.winner_source == "cli" and collision.source == "project"
    assert str(extra) in collision.message and str(project) in collision.message


def test_chinese_path(environment):
    home, work, config = environment
    write(work / ".coding-agent/skills" / "中文技能", "中文技能")

    assert names(discover_skills(config)) == ["中文技能"]


def test_ignore_read_error_is_diagnosed(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    write(root / "keep")
    (root / ".gitignore").mkdir()

    catalog = discover_skills(config)
    assert names(catalog) == ["keep"]
    assert any(diagnostic.kind == "warning" and ".gitignore" in str(diagnostic.path)
               for diagnostic in catalog.diagnostics)


@pytest.mark.parametrize(("pattern", "matches", "visible"), [
    ("**/[!a]?/file", "root/bc/file", "ac/file"),
    (r"\!literal", "!literal", "literal"),
    ("name\\   ", "name ", "name"),
    ("broken[", "broken[", "broken"),
    ("[]a]", "]", "b"),
    (r"dir/\*.md", "dir/*.md", "dir/test.md"),
])
def test_ignore_token_boundaries(tmp_path, pattern, matches, visible):
    from coding_agent.plugins.skills.ignore import IgnoreMatcher

    (tmp_path / ".gitignore").write_text(pattern + "\n", encoding="utf-8")
    matcher, warnings = IgnoreMatcher().extend(tmp_path)
    assert not warnings
    assert matcher.ignores(tmp_path / matches, is_dir=False)
    assert not matcher.ignores(tmp_path / visible, is_dir=False)
