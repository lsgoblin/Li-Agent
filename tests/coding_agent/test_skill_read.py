from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.core.skills import discover_skills, SkillCatalog
from coding_agent.harness.tool_registry import build_default_registry
from coding_agent.plugins.filesystem.read import execute
from coding_agent.plugins.filesystem.write import execute as write
from tests.coding_agent.test_skill_discovery import environment, write as make_skill


async def test_external_resources_paging_and_writes(environment):
    home, work, config = environment
    path = make_skill(home / "extra")
    path.write_text("---\ndescription: useful\n---\n" + "\n".join(f"L{i}" for i in range(450)), encoding="utf-8")
    ref = path.parent / "references/a.txt"
    ref.parent.mkdir()
    ref.write_text("reference", encoding="utf-8")
    outside = home / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path.parent),)))
    args = {"workspace_root": str(work), "skill_catalog": catalog}
    first = await execute(str(path), **args)
    assert first.ok and "后续还有 53 行" in first.content
    assert "L449" in (await execute(str(path), offset=401, **args)).content
    assert (await execute(str(ref), **args)).content == "1: reference"
    assert not (await execute(str(path.parent / "../../secret.txt"), **args)).ok
    assert not (await execute(str(outside), **args)).ok
    assert not (await write(str(ref), "overwritten", workspace_root=str(work))).ok
    assert ref.read_text(encoding="utf-8") == "reference"
    assert not (await execute(str(ref), workspace_root=str(work), skill_catalog=SkillCatalog())).ok


async def test_deleted_binary_oversized_and_no_sibling_grant(environment):
    home, work, config = environment
    path = make_skill(home / "extra")
    direct = home / "direct.md"
    direct.write_text("---\ndescription: direct\n---\nbody", encoding="utf-8")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path), str(direct))))
    args = {"workspace_root": str(work), "skill_catalog": catalog}
    assert not (await execute(str(home / "extra" / "not-registered.txt"), **args)).ok
    sibling = home / "neighbor.txt"
    sibling.write_text("secret", encoding="utf-8")
    assert not (await execute(str(sibling), **args)).ok
    resource = path.parent / "blob"
    resource.write_bytes(b"\x00")
    assert "二进制" in (await execute(str(resource), **args)).content
    resource.write_bytes(b"x" * (1024 * 1024 + 1))
    assert "1 MiB" in (await execute(str(resource), **args)).content
    path.unlink()
    assert not (await execute(str(path), **args)).ok


async def test_directory_replacement_does_not_extend_grant(environment):
    import sys
    if sys.platform != "win32":
        pytest.skip("本项验证 Windows junction，POSIX 符号链接另测")
    import _winapi
    home, work, config = environment
    path = make_skill(home / "extra")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path.parent),)))
    target = home / "replacement"
    target.mkdir()
    (target / "SKILL.md").write_text("secret", encoding="utf-8")
    old = path.parent
    old.rename(home / "old")
    _winapi.CreateJunction(str(target), str(old))
    try:
        assert not (await execute(str(old / "SKILL.md"), workspace_root=str(work), skill_catalog=catalog)).ok
    finally:
        old.rmdir()


async def test_recreated_directory_revokes_grant(environment):
    home, work, config = environment
    path = make_skill(home / "extra")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path.parent),)))
    path.parent.rename(home / "old")
    path.parent.mkdir()
    path.write_text("new unregistered content", encoding="utf-8")
    assert not (await execute(str(path), workspace_root=str(work), skill_catalog=catalog)).ok
