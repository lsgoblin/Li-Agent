"""技能发现与读取的规模上限：超大 SKILL.md 与过深嵌套要给出诊断而不是静默加载或卡住。"""

from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.core.skills import MAX_SKILL_BYTES, MAX_SCAN_DEPTH, discover_skills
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


def write(root, name="sample"):
    return skill_file(root, f"---\nname: {name}\ndescription: useful\n---\nbody", name)


def test_oversized_skill_md_is_diagnosed(environment):
    home, work, config = environment
    root = home / "extra"
    write(root, "good")
    oversized = root / "huge" / "SKILL.md"
    oversized.parent.mkdir(parents=True)
    oversized.write_text("---\nname: huge\ndescription: useful\n---\n" + "x" * (MAX_SKILL_BYTES + 1),
                         encoding="utf-8")

    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(root),)))

    assert [skill.name for skill in catalog.skills] == ["good"]
    assert any("技能文件超过" in diagnostic.message for diagnostic in catalog.diagnostics)


def test_deep_nesting_is_diagnosed(environment):
    home, work, config = environment
    root = home / "extra"
    root.mkdir()
    deep = root
    for index in range(MAX_SCAN_DEPTH + 2):
        deep = deep / f"level{index}"
    write(deep, "deep")

    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(root),)))

    assert not catalog.skills
    assert any("扫描深度超过" in diagnostic.message for diagnostic in catalog.diagnostics)
