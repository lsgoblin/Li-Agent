"""Windows 目录联接（junction）下的技能发现边界。

test_skill_discovery.py 的链接用例用符号链接，在未开启开发者模式的 Windows 上会被跳过；
目录联接不需要该权限，用于在 Windows 上补上循环终止、越界与断链的独立断言。
"""

import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.host.skills import discover_skills
from tests.coding_agent.test_skills import skill_file

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="本项验证 Windows 目录联接；POSIX 符号链接见 test_skill_discovery")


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


def junction(target: Path, link: Path) -> Path:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))
    return link


def remove_junction(link: Path) -> None:
    try:
        link.rmdir()
    except OSError:
        pass


def test_junction_loop_terminates_and_keeps_real_skill(environment):
    home, work, config = environment
    root = home / "extra"
    write(root)
    loop = junction(root, root / "loop")
    try:
        started = time.monotonic()
        catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(root),)))
        elapsed = time.monotonic() - started
    finally:
        remove_junction(loop)

    assert elapsed < 5
    assert [skill.name for skill in catalog.skills] == ["sample"]
    assert not [diagnostic for diagnostic in catalog.diagnostics if diagnostic.kind == "error"]


def test_junction_escape_is_diagnosed_and_not_loaded(environment):
    home, work, config = environment
    root = home / "extra"
    root.mkdir()
    outside = home / "outside"
    write(outside, "outside")
    escape = junction(outside, root / "escape")
    try:
        catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(root),)))
    finally:
        remove_junction(escape)

    assert not catalog.skills
    assert any("目录链接越出授权来源" in diagnostic.message for diagnostic in catalog.diagnostics)


def test_broken_junction_is_diagnosed(environment):
    home, work, config = environment
    root = home / "extra"
    write(root)
    target = home / "missing"
    target.mkdir()
    broken = junction(target, root / "broken")
    target.rmdir()  # 目标被删除后留下断链
    try:
        catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(root),)))
    finally:
        remove_junction(broken)

    assert [skill.name for skill in catalog.skills] == ["sample"]
    assert any(diagnostic.kind == "error" and diagnostic.path.name == "broken"
               for diagnostic in catalog.diagnostics)
