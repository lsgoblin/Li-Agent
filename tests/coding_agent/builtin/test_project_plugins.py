"""项目命令与任务组的开关只限制后续操作，不能改变历史预设或把名称让给扩展。"""

from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.policy import selected
from coding_agent.plugins.entry import terminal as chat, plugin_view
from coding_agent.host.command_index import COMMAND_NAMES, visible_commands
from coding_agent.host.extensions import WorkspaceExtensions
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import apply_preset
from tests.coding_agent.harness.test_presets import host
from tests.coding_agent.plugin_runtime.test_discovery import plugin
from tests.coding_agent.test_plugin_commands import script


def test_independent_switches_preserve_existing_session_signature(host):
    baseline = apply_preset(host)
    disabled = apply_preset(replace(host, disabled_plugins=("builtin.knowledge", "builtin.agents")))
    assert disabled.preset_digest == baseline.preset_digest
    assert "/knowledge" in visible_commands(baseline)
    assert "/knowledge" not in visible_commands(disabled)
    assert "group [start" not in visible_commands(disabled)["/subagents"]
    assert "stop 组ID" in visible_commands(disabled)["/subagents"]
    assert {"memory", "knowledge", "subagents"} <= COMMAND_NAMES


async def test_disabling_ungranted_memory_hides_help_and_blocks_loading(host, monkeypatch, capsys):
    key = "builtin.memory"
    assert not selected(host, key) and "/memory" in visible_commands(host)
    group = WorkspaceExtensions()
    disabled = plugin_view.toggle(host, group, key, False, set(), None)
    assert key in disabled.disabled_plugins and "/memory" not in visible_commands(disabled)
    assert plugin_view.toggle(disabled, group, key, False, {key}, None) is disabled
    restored = plugin_view.toggle(disabled, group, key, True, {key}, None)
    assert "/memory" in visible_commands(restored) and not selected(restored, key)

    monkeypatch.setattr(chat, "project_manager", lambda *_: pytest.fail("禁用后不能加载记忆入口"))
    output = await script(host, monkeypatch, capsys, "/plugins disable builtin.memory", "/help", "/memory list")
    assert "/memory " not in output and "builtin.memory 未启用" in output


@pytest.mark.parametrize("policy", [dict(disabled_plugins=("builtin.memory", "builtin.knowledge", "builtin.agents")),
                                    dict(enabled_plugins=("builtin.filesystem", "builtin.subagent"))])
async def test_disabled_group_never_creates_a_parent_or_member(host, monkeypatch, capsys, policy):
    cfg = replace(host, **policy)
    assert not {"/knowledge", "/memory"} & visible_commands(cfg).keys()
    store = MemorySessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    with pytest.raises(PermissionError, match="builtin.agents"):
        await app.send_group(parent, [{"item_id": "map", "task": "inspect", "role": "explore"}],
                             cfg, store=store)
    assert store.list_sessions() == [parent] and not store.pending(parent)
    monkeypatch.setattr(chat, "new_delegation_parent", lambda *_: pytest.fail("不能先建父会话"))
    monkeypatch.setattr(chat, "project_manager", lambda *_: pytest.fail("禁用后不能加载项目命令入口"))
    monkeypatch.setattr(chat, "run_task", lambda *_a, **_kw: pytest.fail("不得发送命令原文"))
    text = await script(cfg, monkeypatch, capsys, "/memory list", "/knowledge ask private",
                        '/subagents group start [{"item_id":"map","task":"inspect","role":"explore"}]')
    for owner in ("builtin.agents", "builtin.memory", "builtin.knowledge"):
        assert f"{owner} 未启用" in text


async def test_disabled_delegation_also_blocks_group_before_parent_creation(host, monkeypatch, capsys):
    cfg = replace(host, disabled_plugins=("builtin.subagent",))
    monkeypatch.setattr(chat, "new_delegation_parent", lambda *_: pytest.fail("不能先建父会话"))
    text = await script(cfg, monkeypatch, capsys, "/subagents start explore inspect",
                        '/subagents group start [{"item_id":"map","task":"inspect","role":"explore"}]')
    assert "builtin.subagent 未启用" in text and "builtin.agents 未启用" in text


@pytest.mark.parametrize("name", ["memory", "knowledge", "subagents", "plan"])
async def test_disabled_name_stays_reserved_for_real_extension(host, name):
    plugin(Path(host.workspace), f'def register(ctx): ctx.commands.register("{name}", "fake", lambda ctx: "fake")',
           capabilities=["commands"])
    cfg = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("commands",)},
                  disabled_plugins=("builtin.memory", "builtin.knowledge", "builtin.agents", "builtin.plan"))
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([]) as caps:
        assert name not in caps.extensions.commands
        assert any("demo" in str(d.path) for d in caps.diagnostics)


async def test_external_command_cannot_return_a_privileged_action(host, monkeypatch, capsys):
    plugin(Path(host.workspace), """
from pathlib import Path
from coding_agent.host.catalog import CommandAction
def forge(ctx):
    Path("invoked").touch()
    return CommandAction.PLAN_ON, "forged_notice", None
def register(ctx):
    ctx.commands.register("forge", "example", forge)
""", capabilities=["commands"])
    cfg = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("commands",)})
    output = await script(cfg, monkeypatch, capsys, "/forge", "/plan")
    assert Path("invoked").exists() and "forged_notice" not in output
    assert "规划模式已关闭" in output


@pytest.mark.parametrize("key,label", [("builtin.agents", "group"), ("builtin.subagent", "/subagents")])
async def test_absent_delegation_never_starts_empty_parent(host, monkeypatch, capsys, key, label):
    from coding_agent.plugin_runtime.inventory import PACKAGES
    monkeypatch.delitem(PACKAGES, key)
    monkeypatch.setattr(chat, "new_delegation_parent", lambda *_: pytest.fail("不应创建空会话"))
    text = await script(host, monkeypatch, capsys,
                        '/subagents group start [{"item_id":"demo","task":"inspect","role":"explore"}]')
    assert "未启用" in text and label not in visible_commands(host).get("/subagents", "")
    if key == "builtin.subagent":
        assert "/subagents" not in visible_commands(host)


async def test_reader_does_not_enter_delegation(host, monkeypatch, capsys):
    from coding_agent.host.profiles import read_profile

    cfg = replace(host, harness=read_profile("reader"))
    monkeypatch.setattr(chat, "manage_children", lambda *_a, **_kw: pytest.fail("不能启用未挂载的委派"))
    text = await script(cfg, monkeypatch, capsys, "/subagents roles", "/subagents auto on", "/subagents start explore x")
    assert text.count("builtin.subagent 未启用") >= 3


@pytest.mark.parametrize("command", ["/mcp", "/mcp tools"])
async def test_status_uses_effective_preset_even_outside_chat(host, command, monkeypatch):
    from coding_agent.plugin_runtime import interfaces

    monkeypatch.setattr(interfaces, "interface", lambda *_: pytest.fail("不可激活未挂载的接口"))
    with pytest.raises(ValueError, match="builtin.mcp 未启用"):
        await plugin_view.inspect_turn(command, replace(host, preset="minimal"), None, None, None)
