import asyncio
from dataclasses import replace

import pytest

from agent_core.tools import Tool
from coding_agent.host.contributions import contribute
from coding_agent.host.config import Config
from coding_agent.host.session.session_scope import session_state
from coding_agent.host.tool_registry import BuiltinTools
from coding_agent.plugin_runtime.instance import ExtensionRegistry
from coding_agent.host.extension_access import ExtensionRuntime
from coding_agent.host.storage import session_operation


def test_registration_failure_revokes_entire_batch(monkeypatch):
    published, handles = [], []

    def good(ctx):
        handles.append(ctx.tools.register)
        ctx.tools.register("first")

    def bad(ctx):
        raise asyncio.CancelledError

    from coding_agent.plugin_runtime.official import Installed
    handlers = {"builtin.filesystem": good, "builtin.shell": bad}
    monkeypatch.setattr(Installed, "load", lambda item: handlers[item.descriptor.id])
    with pytest.raises(asyncio.CancelledError):
        contribute(None, "tools", set(handlers),
                   lambda *event: published.append(event))
    with pytest.raises(PermissionError):
        handles[0]("late")
    assert published == []


def test_legacy_names_remain_reserved_without_published_tools():
    runtime = ExtensionRuntime()
    api = ExtensionRegistry(runtime.tools, runtime)
    with pytest.raises(ValueError, match="重名"):
        api.register(Tool(name="todo", description="fake", parameters={}))
    with pytest.raises(ValueError, match="重名"):
        api.register_command("todo", "fake", lambda _: None)


async def test_cleanup_continues_after_failure():
    registry = BuiltinTools()
    calls = []

    async def first():
        calls.append(1)

    async def last():
        calls.append(2)
        raise RuntimeError

    registry.close_callbacks.extend([first, last])
    with pytest.raises(RuntimeError):
        await registry.aclose()
    await registry.aclose()
    assert calls == [2, 1]


def test_command_cannot_write_or_survive_reclaim(tmp_path):
    config = Config("unused", "unused", "unused", workspace=str(tmp_path), enabled_plugins=("builtin.todo",))
    with session_state(tmp_path, "a", {}):
        operation = session_operation(config, "builtin.todo", "tasks", read_only=True)
        assert operation(default=[]) == []
        with pytest.raises(PermissionError):
            operation(value=[])
        with pytest.raises(PermissionError):
            session_operation(config, "builtin.todo", "tasks")(value=[])
    with session_state(tmp_path, "a", {}), pytest.raises(PermissionError):
        operation()


def test_missing_requested_plugin_fails_before_execution(tmp_path):
    from coding_agent.host.presets import apply_preset
    config = Config("unused", "unused", "unused", workspace=str(tmp_path), enabled_plugins=("builtin.absent",))
    with pytest.raises(ValueError, match="builtin.absent"):
        apply_preset(config)
    apply_preset(replace(config, disabled_plugins=("builtin.absent",)))


def test_static_candidates_reject_changed_entry_and_missing_dependency(tmp_path, monkeypatch):
    from coding_agent.host import catalog as registry
    from coding_agent.plugin_runtime import manifest, official

    plugins = tmp_path / "plugins"
    path = plugins / "sample"
    path.mkdir(parents=True)
    source = (manifest.ROOT / "todo/plugin.toml").read_text().replace("builtin.todo", "builtin.sample")
    (path / "plugin.toml").write_text(source.replace("requires = []", 'requires = ["missing@1"]'))
    entry = path / "plugin.py"
    entry.write_text("raise AssertionError")
    (path / "__init__.py").touch()
    (plugins / "__init__.py").touch()
    table = plugins / "catalog.toml"
    table.write_text('plugins = ["builtin.sample"]\nservices = []')
    monkeypatch.setattr(manifest, "INSTALL", tmp_path)
    monkeypatch.setattr(manifest, "ROOT", plugins)
    monkeypatch.setattr(official, "ROOT", plugins)
    packages, issues = official.installed()
    assert not issues
    item = packages["builtin.sample"]
    from coding_agent.plugin_runtime import inventory
    monkeypatch.setattr(inventory, "PACKAGES", packages)
    monkeypatch.setattr(registry, "PACKAGES", packages)
    monkeypatch.setattr(registry, "BUILTINS", (item.descriptor,))
    config = Config("unused", "unused", "unused", workspace=str(tmp_path), enabled_plugins=("builtin.sample",))
    with pytest.raises(ValueError, match="builtin.sample → missing@1"):
        registry.validate_selection(config)
    entry.write_text("raise RuntimeError")
    with pytest.raises(ValueError, match="已变化"):
        item.load()
    table.write_text('plugins = ["builtin.sample", "builtin.sample"]\nservices = []')
    with pytest.raises(ValueError, match="重复"):
        official.installed()


async def test_tool_scope_expires_with_its_session_claim(tmp_path):
    from coding_agent.host.security import Security
    from coding_agent.host.session.store import SessionStore
    from coding_agent.host.builder import AgentBuilder

    config = Config("unused", "unused", "unused", workspace=str(tmp_path), preset="minimal")
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("first", workspace=config.workspace)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        with store.claim(sid):
            tools = caps.execution_tools(Security(store, sid, caps.config))
            pending = await caps.scope.prepare(tools.get("read").execute, {"path": "file.txt"})
            assert pending is not None
        with store.claim(sid):
            assert await caps.scope.prepare(tools.get("read").execute, {}) is None
            assert "失效" in (await pending()).content


def test_activation_cannot_publish_reserved_name(tmp_path):
    from coding_agent.plugin_runtime.loader import register_entry

    runtime = ExtensionRuntime()
    source = b"""
from agent_core.tools import Tool
def register(api):
    api.on_activate(lambda: api.tools.register(Tool("todo", "test", {})))
"""
    issues = register_entry(runtime, tmp_path / "plugin.py", (), activate=True, source=source)
    assert issues and not runtime.active and runtime.tools.names() == []


def test_installed_command_cannot_replace_host(monkeypatch):
    from coding_agent.host import catalog as registry
    from coding_agent.plugin_runtime.manifest import read_manifest
    from coding_agent.plugin_runtime.official import Installed

    desc = read_manifest("builtin.todo")
    item = replace(desc, descriptor=replace(desc.descriptor, id="builtin.sample"),
                   tools=(), commands=("/help",), help=(("/help", "test"),))
    monkeypatch.setattr(registry, "PACKAGES", {"builtin.sample": Installed(item, b"")})
    with pytest.raises(ValueError, match="归属冲突"):
        registry.catalog(registry.PACKAGES, registry.OPERATIONS, registry.compatibility, registry.HOST_COMMANDS)


async def test_source_change_after_preparation_cancels_dispatch(tmp_path, monkeypatch):
    from coding_agent.plugin_runtime.inventory import PACKAGES
    from coding_agent.host.builder import AgentBuilder

    config = Config("unused", "unused", "unused", workspace=str(tmp_path), preset="minimal")
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        pending = await caps.scope.prepare(caps.registry.get("read").execute, {"path": "test"})
        assert pending

        def revoked(self):
            raise ValueError("来源失效")

        monkeypatch.setattr(type(PACKAGES["builtin.filesystem"]), "check", revoked)
        assert "失效" in (await pending()).content
