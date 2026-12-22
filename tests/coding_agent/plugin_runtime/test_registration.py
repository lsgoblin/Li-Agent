from dataclasses import replace
from pathlib import Path

import pytest

from agent_core.events import RunEvent
from coding_agent.config import Config
from coding_agent.harness.builder import AgentBuilder
from tests.coding_agent.plugin_runtime.test_discovery import plugin

CAPS = ("tools", "commands", "prompts", "events", "hooks", "lifecycle", "context", "resources")
SOURCE = '''
from pathlib import Path
from agent_core.tools import Tool, ToolResult
log = Path(%r)

def note(value):
    with log.open("a") as stream:
        print(value, file=stream)

async def echo():
    return ToolResult(True, "pong")

def register(ctx):
    assert ctx.config.get("other") is None
    ctx.logger.info("start %%s %%s", ctx.config.get("key"), "sk-fake")
    assert ctx.resources.read_text("hello") == "resource"
    assert "commands" in ctx.capabilities
    ctx.tools.register(Tool("ping", "ping", {"type":"object", "properties":{}}, echo))
    ctx.commands.register("demo", "demo", lambda command: ctx.descriptor.id)
    ctx.prompts.register("identity", "Local plugin")
    ctx.events.on("run_start", lambda event: note("event"))
    ctx.hooks.register("before_tool", lambda name: name != "write")
    ctx.lifecycle.on_activate(lambda: note("start"))
    ctx.lifecycle.on_cleanup(lambda: note("stop"))
    ctx.context.register_transform(lambda messages: messages + [{"role":"user","content":"transformed"}])
'''


@pytest.fixture
def registered(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    log = tmp_path / "log"
    entry = plugin(tmp_path, SOURCE % str(log), directory=True, capabilities=CAPS, config_keys=["key"])
    folder = entry.parent / "resources"
    folder.mkdir()
    (folder / "hello").write_text("resource")
    config = Config(api_key="hidden", model="test", base_url="local", workspace=str(tmp_path),
                    trust_project_extensions=True, plugin_grants={"project:demo": CAPS},
                    plugin_config={"demo": {"key": "private-value", "other": "private"}})
    return config, entry, log


async def test_all_contributions_share_owner(registered, caplog):
    config, _, log = registered
    caplog.set_level("INFO")
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        runtime = caps.extensions.plugins["demo"]
        assert runtime.commands["demo"].handler(None) == "demo"
        assert runtime.prompts["identity"].content == "Local plugin"
        assert (await caps.registry.get("ping").execute()).content == "pong"
        assert not (await caps.registry.get("write").execute(path="blocked", content="x")).ok
        await caps.extensions.emit(RunEvent("run_start", "run", 1, "session", 0, {}))
        assert (await caps.extensions.transform([], budget=10000, tools=[]))[-1]["content"] == "transformed"
    assert not runtime.commands and not runtime.prompts and not runtime.guards and not runtime.tools.names()
    assert log.read_text().splitlines() == ["start", "event", "stop"]
    assert "private-value" not in caplog.text and "sk-fake" not in caplog.text and "[REDACTED]" in caplog.text
    disabled = await AgentBuilder.build(replace(config, disabled_plugins=("demo",)))
    async with disabled.turn([]) as caps:
        assert not caps.extensions.commands and "ping" not in caps.registry.names()


@pytest.mark.parametrize("extra", ['raise RuntimeError("private")', 'ctx.resources.read_text("../plugin.py")',
                                    'ctx.lifecycle.on_activate(lambda: 1/0)', 'ctx.prompts.register("identity", "x")'])
async def test_entire_candidate_rolled_back(registered, extra):
    config, entry, log = registered
    entry.write_text(entry.read_text() + "    " + extra)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "ping" not in caps.registry.names() and not caps.extensions.plugins and not caps.extensions.commands
        assert any("失败" in d.message for d in caps.diagnostics)
    if log.exists():
        assert log.read_text().splitlines() == ["start", "stop"]


async def test_undeclared_command_does_not_publish_prior_tool(registered):
    import json
    config, entry, _ = registered
    manifest = entry.with_suffix(".json")
    data = json.loads(manifest.read_text())
    data["capabilities"].remove("events")
    manifest.write_text(json.dumps(data))
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert not caps.extensions.commands and "ping" not in caps.registry.names()
        assert any("PermissionError" in item.message for item in caps.diagnostics)


async def test_resource_link_rejected(registered):
    config, entry, _ = registered
    resource = entry.parent / "resources/hello"
    resource.unlink()
    resource.symlink_to(entry)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert not caps.extensions.plugins
        assert any("失败" in item.message for item in caps.diagnostics)


async def test_idle_reload_reuse_guard_failure_rollback_and_revoke(registered):
    from coding_agent.core.extensions import WorkspaceExtensions, refresh_chat_extension

    config, entry, log = registered
    entry.write_text(entry.read_text().replace('lambda name: name != "write"', 'lambda name: 1/0'))

    def refresh(group, current):
        return refresh_chat_extension(group, current, root=Path(config.workspace), reserved_commands=(), reload=True)

    group, _ = refresh(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    group, _ = refresh(group, config)
    assert group.plugins["demo"] is old and log.read_text().splitlines() == ["start"]
    entry.write_text(entry.read_text() + "    ctx.lifecycle.on_activate(lambda: 1/0)")
    group, diagnostics = refresh(group, config)
    assert group.plugins["demo"] is old and any("保留上一份" in d.message for d in diagnostics)
    agent = await AgentBuilder.build(config, group)
    async with agent.turn([]) as caps:
        assert not (await caps.registry.get("write").execute(path="sentinel", content="no")).ok
    assert old.active
    group, _ = refresh(group, replace(config, plugin_grants={}))
    assert not group.active and not group.commands
    group.cleanup()
    assert log.read_text().splitlines() == ["start", "start", "stop", "stop"]


async def test_cancel_and_stale_dispatch(registered):
    import asyncio
    config, entry, log = registered
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        call = caps.registry.get("ping").execute
        assert (await call()).ok
    assert not (await call()).ok
    entry.write_text(entry.read_text() + """
    def cancel():
        import asyncio
        raise asyncio.CancelledError()
    ctx.lifecycle.on_activate(cancel)
""")
    with pytest.raises(asyncio.CancelledError):
        async with agent.turn([]):
            pytest.fail("cancelled candidate published")
    assert log.read_text().splitlines() == ["start", "stop"] * 2


async def test_single_plugin_cannot_bypass_revocation(registered):
    config, _, _ = registered
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        instance = caps.extensions.plugins["demo"]
        other = await AgentBuilder.build(replace(config, plugin_grants={}), instance)
        async with other.turn([]) as rebound:
            assert "ping" not in rebound.registry.names()
            assert "Local plugin" not in rebound.preview.text
        assert instance.active


@pytest.mark.parametrize("chat", [True, False])
@pytest.mark.parametrize("revoke", ["project", "single"])
async def test_final_authority_after_later_plugin(registered, chat, revoke, monkeypatch):
    import json
    from agent_core.tools import ToolRegistry
    from coding_agent.core.extensions import WorkspaceExtensions, refresh_chat_extension, load_workspace_extensions
    from coding_agent.core.skill_settings import remember_project_trust

    config, entry, log = registered
    root = Path(config.workspace)
    remember_project_trust(root, True, extensions=True)
    grants = {"project:demo": CAPS, "project:last": ("commands", "lifecycle")}
    config = replace(config, trust_project_extensions=None, plugin_grants=grants)
    # 通过宿主回调模拟仅撤掉第一个插件的能力授权。
    monkeypatch.setattr("coding_agent.plugin_runtime.permissions.revoke_first",
                        lambda: grants.pop("project:demo"), raising=False)
    last = entry.parent.parent / "last.py"
    last.with_suffix(".json").write_text(json.dumps(
        dict(id="last", version="1", api_version=1, capabilities=["commands", "lifecycle"])))
    action = (f"remember_project_trust(Path({str(root)!r}), False, extensions=True)"
              if revoke == "project" else "permissions.revoke_first()")
    last.write_text(f"""
from pathlib import Path
from coding_agent.core.skill_settings import remember_project_trust
from coding_agent.plugin_runtime import permissions

def stop():
    with Path({str(log)!r}).open("a") as f:
        print("last stop", file=f)

def register(ctx):
    ctx.commands.register("last", "last", lambda ctx: "ok")
    ctx.lifecycle.on_cleanup(stop)
    ctx.lifecycle.on_activate(lambda: {action})
""")
    tools = ToolRegistry()
    if chat:
        group, diagnostics = refresh_chat_extension(WorkspaceExtensions(), config, root=root,
                                                    reserved_commands=(), reload=True)
        group.add_tools(tools)
    else:
        group, diagnostics = load_workspace_extensions(tools, config, activate=True)
    assert "demo" not in group.plugins and "ping" not in tools.names()
    assert set(group.commands) == ({"last"} if revoke == "single" else set())
    assert group.active == (revoke == "single")
    assert all(not r.prompts and not r.guards and not r.transforms for r in group._runtimes())
    await group.emit(RunEvent("run_start", "run", 1, "session", 0, {}))
    group.cleanup()
    group.cleanup()
    lines = log.read_text().splitlines()
    assert lines.count("stop") == lines.count("last stop") == 1 and "event" not in lines


@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("change", [{"plugin_grants": {}}, {"disabled_plugins": ("demo",)},
                                    {"trust_project_extensions": False}])
async def test_recheck_borrowed_instance_and_bound_tool(registered, single, change):
    from coding_agent.core.extensions import can_borrow_extensions

    config, _, log = registered
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        old = caps.extensions.plugins["demo"]
        borrowed = old if single else caps.extensions
        call = caps.registry.get("ping").execute
        assert (await call()).ok
        current = replace(config, **change)
        assert not can_borrow_extensions(borrowed, current)
        rebound = await AgentBuilder.build(current, borrowed)
        async with rebound.turn([]) as turn:
            assert "ping" not in turn.registry.names() and not turn.extensions.commands
            assert "Local plugin" not in turn.preview.text
        assert old.active and log.read_text().splitlines() == ["start"]
        config.plugin_grants.clear()
        assert not (await call()).ok
    assert not (await call()).ok and log.read_text().splitlines() == ["start", "stop"]


def _reload(group, config):
    from coding_agent.core.extensions import refresh_chat_extension
    return refresh_chat_extension(group, config, root=Path(config.workspace), reserved_commands=(), reload=True)


@pytest.mark.parametrize("in_place", [False, True])
def test_reload_declared_values_only(registered, in_place):
    from coding_agent.core.extensions import WorkspaceExtensions

    config, entry, log = registered
    entry.write_text(entry.read_text().replace('lambda command: ctx.descriptor.id',
                                               'lambda command: ctx.config.get("key", "missing")'))
    config = replace(config, plugin_config={"demo": {"key": "old"}})
    group, _ = _reload(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    assert group.commands["demo"].handler(None) == "old"
    config.plugin_config["demo"]["other"] = "ignored"
    group, _ = _reload(group, config)
    assert group.plugins["demo"] is old
    for settings, expected in [({"key": "new"}, "new"), ({}, "missing")]:
        if in_place:
            config.plugin_config["demo"].clear()
            config.plugin_config["demo"].update(settings)
        else:
            config = replace(config, plugin_config={"demo": settings})
        group, _ = _reload(group, config)
        assert group.commands["demo"].handler(None) == expected
        assert not old.active
        old = group.plugins["demo"]
        group, _ = _reload(group, config)
        assert group.plugins["demo"] is old
    group.cleanup()
    assert log.read_text().splitlines().count("start") == log.read_text().splitlines().count("stop") == 3


async def test_nested_config_invalidates_borrow_and_failed_reload(registered):
    from coding_agent.core.extensions import WorkspaceExtensions, can_borrow_extensions

    config, entry, log = registered
    config = replace(config, plugin_config={"demo": {"key": {"items": ["old"]}}})
    group, _ = _reload(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    config.plugin_config["demo"]["key"]["items"][0] = "new"
    assert not can_borrow_extensions(old, config) and not can_borrow_extensions(group, config)
    entry.write_text(entry.read_text() + "    ctx.lifecycle.on_activate(lambda: 1/0)")
    group, diagnostics = _reload(group, config)
    assert not old.active and not group.plugins and not group.commands
    assert all("保留上一份" not in d.message for d in diagnostics)
    await old.emit(RunEvent("run_start", "run", 1, "session", 0, {}))
    assert log.read_text().splitlines().count("stop") == 2 and "event" not in log.read_text()


async def test_nested_log_values_and_formatting(registered, caplog):
    import json

    config, entry, _ = registered
    caplog.set_level("INFO")
    manifest = entry.with_suffix(".json")
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "config_keys": ["nested"]}))
    nested = {"field": "SYNTHETIC_812", "items": [{"token": "SYNTHETIC_913"}, ("SYNTHETIC_714", "SYNTHETIC_\n715", "SYNTHETIC_你好", 812913714)]}
    config = replace(config, plugin_config={"demo": {"nested": nested}})
    entry.write_text("""
def register(ctx):
    data = ctx.config.get("nested")
    ctx.logger.info(data)
    ctx.logger.info("payload=%r token=%s", data, data["items"][0]["token"])
    ctx.logger.info("mapped=%(field)s", data)
    ctx.logger.info("tuple=%s", data["items"][1])
    ctx.logger.info("ascii=%a count=%d", data["items"][1][2], data["items"][1][3])
""")
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "SYNTHETIC_" not in caplog.text and "812913714" not in caplog.text
        assert "demo" in caps.extensions.plugins
    assert "mapped=[REDACTED]" in caplog.text and "payload=" in caplog.text and "tuple=" in caplog.text
    assert nested["field"] == "SYNTHETIC_812"


async def test_batch_revocation_detaches_previous_events(registered):
    import json
    from coding_agent.core.extensions import WorkspaceExtensions
    from coding_agent.core.skill_settings import remember_project_trust

    config, entry, log = registered
    root = Path(config.workspace)
    remember_project_trust(root, True, extensions=True)
    config = replace(config, trust_project_extensions=None, plugin_grants={"project:demo": CAPS, "project:last": ()})
    group, _ = _reload(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    event = RunEvent("run_start", "run", 1, "session", 0, {})
    await group.emit(event)
    last = entry.parent.parent / "last.py"
    last.with_suffix(".json").write_text(json.dumps(dict(id="last", version="1", api_version=1)))
    last.write_text(f"""from pathlib import Path
from coding_agent.core.skill_settings import remember_project_trust
def register(ctx):
    remember_project_trust(Path({str(root)!r}), False, extensions=True)
""")
    group, _ = _reload(group, config)
    await group.emit(event)
    await old.emit(event)
    group.cleanup()
    assert not old.active and not old.hooks and not group.commands
    assert log.read_text().splitlines() == ["start", "event", "stop"]


@pytest.mark.parametrize("settings", [{"key": "changed"}, {}])
def test_failed_candidate_cannot_restore_stale_settings(registered, settings):
    from coding_agent.core.extensions import WorkspaceExtensions

    config, entry, log = registered
    group, _ = _reload(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    entry.write_text(entry.read_text() + "    raise RuntimeError('candidate failed')")
    group, diagnostics = _reload(group, replace(config, plugin_config={"demo": settings}))
    assert not old.active and not group.plugins and not group.commands
    assert not any("保留上一份" in d.message for d in diagnostics)
    assert log.read_text().splitlines() == ["start", "stop"]


def test_config_snapshot_is_typed_and_separate_from_plugin_copy(registered):
    from coding_agent.core.extensions import WorkspaceExtensions

    config, entry, _ = registered
    config = replace(config, plugin_config={"demo": {"key": {"items": [True]}}})
    entry.write_text("""
def register(ctx):
    items = ctx.config["key"]["items"]
    answer = type(items[0]).__name__
    items.clear()
    ctx.commands.register("demo", "demo", lambda command: answer)
""")
    group, _ = _reload(WorkspaceExtensions(), config)
    old = group.plugins["demo"]
    assert group.commands["demo"].handler(None) == "bool"
    group, _ = _reload(group, config)
    assert group.plugins["demo"] is old
    config.plugin_config["demo"]["key"]["items"][0] = 1
    group, _ = _reload(group, config)
    assert group.commands["demo"].handler(None) == "int"
    group.cleanup()


def test_batch_config_change_drops_prior_contributions(registered, monkeypatch):
    from coding_agent.core.extensions import WorkspaceExtensions
    from coding_agent.plugin_runtime import permissions

    config, entry, log = registered
    monkeypatch.setattr(permissions, "drop_setting", lambda: config.plugin_config["demo"].pop("key"),
                        raising=False)
    entry.write_text(entry.read_text() + """
    from coding_agent.plugin_runtime.permissions import drop_setting
    ctx.lifecycle.on_activate(drop_setting)
""")
    group, _ = _reload(WorkspaceExtensions(), config)
    assert not group.plugins and not group.commands
    assert log.read_text().splitlines() == ["start", "stop"]


@pytest.mark.parametrize("borrow", [False, True])
async def test_inspection_keeps_schema_but_denies_all_execution(registered, tmp_path, borrow):
    config, _, log = registered
    owner = await AgentBuilder.build(config)
    async with owner.turn([]) as live:
        assert not (await live.registry.get("write").execute(path="blocked", content="no")).ok
        agent = await AgentBuilder.build(config, live.extensions if borrow else None)
        async with agent.turn([], activate=False) as preview:
            assert preview.registry.schemas() == live.registry.schemas()
            assert not (await preview.registry.get("write").execute(path="blocked", content="no")).ok
            assert not (await preview.registry.get("ping").execute()).ok
            assert not (tmp_path / "blocked").exists()
        assert (await live.registry.get("ping").execute()).ok
    assert log.read_text().splitlines() == ["start", "stop"]


@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("outcome", ["broken", "revoked_before", "revoked_during", "success"])
async def test_preview_cannot_supply_executable_instances(registered, single, outcome):
    from coding_agent.core.extensions import can_borrow_extensions

    config, entry, log = registered
    if outcome == "broken":
        entry.write_text(entry.read_text().replace('lambda: note("start")', 'lambda: (note("start"), 1/0)'))
    owner = await AgentBuilder.build(config)
    async with owner.turn([], activate=False) as preview:
        old = preview.extensions.plugins["demo"]
        borrowed = old if single else preview.extensions
        preview_call = preview.registry.get("ping").execute
        assert not old.active and not log.exists() and not (await preview_call()).ok
        assert not can_borrow_extensions(borrowed, config)
        if outcome == "revoked_before":
            config.plugin_grants.clear()
        assert ("Local plugin" in preview.preview.text) == (outcome != "revoked_before")
        agent = await AgentBuilder.build(config, borrowed)
        async with agent.turn([]) as live:
            assert live.extensions is not borrowed
            if outcome in ("broken", "revoked_before"):
                assert "ping" not in live.registry.names() and not live.extensions.commands
                assert "Local plugin" not in live.preview.text
            else:
                current = live.extensions.plugins["demo"]
                assert current is not old and current.active
                assert log.read_text().splitlines() == ["start"]
                call = live.registry.get("ping").execute
                assert (await call()).ok
                if outcome == "revoked_during":
                    live.config.plugin_grants.clear()
                    assert not (await call()).ok
            assert not old.active and not (await preview_call()).ok
        if outcome == "revoked_before":
            assert not log.exists()
        else:
            assert log.read_text().splitlines() == ["start", "stop"]
        if outcome in ("revoked_during", "success"):
            assert not (await call()).ok
        assert old.module_name and "ping" in old.tools.names()
    assert not old.module_name and not old.tools.names() and not (await preview_call()).ok


async def test_changed_source_revokes_prepared_and_bound_tools(registered):
    config, entry, log = registered
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        call = caps.registry.get("ping").execute
        prepared = await caps.scope.prepare(call, {})
        assert prepared and (await call()).ok
        entry.write_text("raise RuntimeError('replaced')")
        assert not (await prepared()).ok and not (await call()).ok
    assert log.read_text().splitlines() == ["start", "stop"]
