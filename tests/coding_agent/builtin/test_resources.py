from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.core.prompt_templates import discover_prompt_templates, expand_prompt_input
from coding_agent.core.skills import discover_skills, expand_skill_input
from coding_agent.harness.builder import AgentBuilder


async def test_resources_are_independent_and_disabled_catalog_cannot_be_borrowed(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    work = tmp_path / "work"
    work.mkdir()
    config = Config(api_key="x", model="x", base_url="x", workspace=str(work))
    skill = home / ".coding-agent/skills/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\ndescription: demo skill\n---\nprivate body")
    template = home / ".coding-agent/prompts/demo.md"
    template.parent.mkdir()
    template.write_text("template $1")
    catalog = discover_skills(config)
    agent = await AgentBuilder.build(config, catalog=catalog)
    async with agent.turn([]) as caps:
        assert "demo skill" in caps.prompt[0] and "private body" not in caps.prompt[0]
    assert "private body" in expand_skill_input("/skill:demo", catalog)
    config = replace(config, disabled_plugins=("builtin.skills",))
    agent = await AgentBuilder.build(config, catalog=catalog)
    assert not agent.catalog.grants and not agent.catalog.commands
    assert expand_prompt_input("/prompt:demo hello", config) == "template hello"
    config = replace(config, disabled_plugins=("builtin.templates",))
    assert discover_prompt_templates(config) == ({}, [])
    assert discover_skills(config).skills
    with pytest.raises(ValueError, match="未知提示模板"):
        expand_prompt_input("/prompt:demo hello", config)


@pytest.mark.parametrize("mode", ["other", "revoked", "disabled"])
async def test_catalog_borrow_uses_target_authority(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    source, target = tmp_path / "source", tmp_path / "target"
    target.mkdir()
    (source / ".coding-agent").mkdir(parents=True)
    (source / ".coding-agent/settings.json").write_text('{"skills":["../../external"]}')
    skill = tmp_path / "external/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\ndescription: synthetic-description\n---\nsynthetic-body")
    config = Config(api_key="x", model="x", base_url="x", workspace=str(source), trust_project_skills=True)
    catalog = discover_skills(config)
    assert "synthetic-body" in expand_skill_input("/skill:demo", catalog)
    if mode == "other":
        config = config.for_workspace(target)
    elif mode == "revoked":
        config = replace(config, trust_project_skills=False)
    else:
        config = replace(config, no_skills=True)
    agent = await AgentBuilder.build(config, catalog=catalog)
    async with agent.turn([]) as caps:
        assert "synthetic-description" not in caps.prompt[0]
        with pytest.raises(ValueError):
            expand_skill_input("/skill:demo", caps.catalog)
        assert caps.catalog.resolve_read(skill) is None
        assert not (await caps.registry.get("read").execute(path=str(skill))).ok
