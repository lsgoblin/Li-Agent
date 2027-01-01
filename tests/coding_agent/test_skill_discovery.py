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
    return home, work, Config(api_key="unused", base_url="http://127.0.0.1:1", model="test", workspace=str(work), trust_project_skills=True)


def write(root, name="sample"):
    return skill_file(root, f"---\nname: {name}\ndescription: useful\n---\nbody", name)


def test_sources_collision_and_realpath_dedup(environment):
    home, work, config = environment
    project = write(work / ".coding-agent/skills")
    write(home / ".coding-agent/skills")
    extra = write(home / "extra")
    catalog = discover_skills(replace(config, skill_paths=(str(extra), str(extra))))
    assert len(catalog.skills) == 1 and catalog.skills[0].file_path == extra
    collisions = [d for d in catalog.diagnostics if d.kind == "collision"]
    assert len(collisions) == 2 and collisions[0].winner_path == extra
    assert collisions[0].path == project


def test_root_file_rules_stop_recursion_and_hidden(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    outer = write(root, "outer")
    write(outer.parent / "references", "inner")
    root.joinpath("direct.md").write_text("---\nname: direct\ndescription: useful\n---", encoding="utf-8")
    agents = work / ".agents/skills"
    write(agents / "nested", "nested")
    agents.joinpath("direct.md").write_text("---\ndescription: ignored\n---", encoding="utf-8")
    write(root / ".hidden", "hidden")
    write(root / "node_modules", "dependency")
    names = [s.name for s in discover_skills(config).skills]
    assert names == ["direct", "outer", "nested"]


def test_untrusted_and_no_defaults(environment):
    home, work, config = environment
    project = write(work / ".coding-agent/skills")
    user = write(home / ".coding-agent/skills", "user")
    assert [s.name for s in discover_skills(replace(config, trust_project_skills=False)).skills] == ["user"]
    assert not discover_skills(replace(config, no_skills=True)).skills
    assert [s.file_path for s in discover_skills(replace(config, no_skills=True, skill_paths=(str(user),))) .skills] == [user]
    assert not discover_skills(replace(config, no_skills=True, trust_project_skills=False, skill_paths=(str(project),))).skills
    assert discover_skills(replace(config, skill_paths=(str(home / "missing"),))).diagnostics


def test_links_cannot_escape_and_cycle_terminates(environment):
    home, work, config = environment
    root = home / "extra"
    root.mkdir()
    outside = write(home / "other", "outside")
    try:
        (root / "escape").symlink_to(outside.parent, target_is_directory=True)
        (root / "loop").symlink_to(root, target_is_directory=True)
        (root / "broken").symlink_to(root / "missing")
    except OSError as exc:
        pytest.skip(f"当前平台无法创建符号链接：{exc}")
    catalog = discover_skills(replace(config, skill_paths=(str(root),), no_skills=True))
    assert not catalog.skills and len(catalog.diagnostics) == 2


def test_permission_error_is_diagnosed(environment, monkeypatch):
    import os
    home, _, config = environment
    write(home / "extra")
    original = os.scandir
    def denied(path):
        if Path(path) == home / "extra":
            raise PermissionError("fixture denied")
        return original(path)
    monkeypatch.setattr(os, "scandir", denied)
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(home / "extra"),)))
    assert not catalog.skills and "fixture denied" in catalog.diagnostics[0].message


def test_source_replacement_during_discovery_is_rejected(environment, monkeypatch):
    from coding_agent.plugins.skills import parser as skills
    home, _, config = environment
    path = write(home / "extra")
    original = skills.parse_skill
    def changed(candidate, source, **kwargs):
        result = original(candidate, source, **kwargs)
        path.parent.parent.rename(home / "old-extra")
        path.parent.mkdir(parents=True)
        path.write_text("unregistered", encoding="utf-8")
        return result
    monkeypatch.setattr(skills, "parse_skill", changed)
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path.parent.parent),)))
    assert not catalog.skills and any("发现期间变化" in d.message for d in catalog.diagnostics)
