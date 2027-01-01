"""会话创建前后的工具声明保持一致，执行权限只属于一次有效轮次。"""

from pathlib import Path

import pytest

from agent_core.tools import Tool, ToolResult
from coding_agent.host.config import Config
from coding_agent.host.extensions import ExtensionRuntime
from coding_agent.host.security import Security
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    config = Config("unused", "http://127.0.0.1:1", "local", workspace=str(tmp_path))
    return config, SessionStore(tmp_path / "sessions")


async def test_bind_once_without_changing_preflight_or_escaping_turn(host):
    config, store = host
    agent = await AgentBuilder.build(config)
    calls = []

    async def dispatch(*, task, on_update):
        calls.append(task)
        return ToolResult(True, task)

    async with agent.turn([], delegation=True) as caps:
        preview = caps.preview
        schemas = caps.registry.schemas()
        declaration = caps.registry.get("delegate_task")
        sid = store.new_session("parent", workspace=config.workspace)
        with store.claim(sid):
            security = Security(store, sid, caps.config)
            tools = caps.execution_tools(security, dispatch_child=dispatch)
            assert caps.preview is preview and tools.schemas() == schemas
            assert all(callable(tool.execute) for tool in tools)
            assert declaration.execute is None and tools.get("delegate_task") is not declaration
            with pytest.raises(PermissionError):
                caps.execution_tools(security, dispatch_child=dispatch)
            execute = tools.get("delegate_task").execute
            assert not (await execute(task=" ", on_update=ignore)).ok
            assert (await execute(task="inspect", on_update=ignore)).ok
    assert not (await execute(task="late", on_update=ignore)).ok
    assert calls == ["inspect"]


async def ignore(_):
    pass


async def test_legacy_declaration_does_not_block_other_tools_or_gain_authority(host, tmp_path):
    config, store = host
    extension = ExtensionRuntime(path=tmp_path / "plugin.py")
    extension.tools.register(Tool("legacy", "declaration only", {"type": "object"}))
    agent = await AgentBuilder.build(config, extension)
    async with agent.turn([]) as caps:
        sid = store.new_session("task", workspace=config.workspace)
        with store.claim(sid):
            tools = caps.execution_tools(Security(store, sid, caps.config))
            assert tools.schemas() == caps.registry.schemas()
            assert tools.get("read").execute is caps.registry.get("read").execute
            assert caps.registry.get("legacy").execute is None
            execute = tools.get("legacy").execute
            assert await caps.scope.prepare(execute, {}) is None
            assert not (await execute()).ok


async def test_missing_dispatch_preview_and_expired_turn_cannot_run(host):
    config, store = host
    agent = await AgentBuilder.build(config)
    sid = store.new_session("parent", workspace=config.workspace)
    security = Security(store, sid, agent.config)
    async with agent.turn([], delegation=True) as caps:
        with pytest.raises(PermissionError, match="委派"):
            caps.execution_tools(security)
    async with agent.turn([], delegation=True, activate=False) as preview:
        with pytest.raises(PermissionError, match="轮次"):
            preview.execution_tools(security, dispatch_child=ignore)
    async with agent.turn([]) as expired:
        pass
    with pytest.raises(PermissionError, match="轮次"):
        expired.execution_tools(security)


@pytest.mark.parametrize("options", [dict(delegated=True), dict(delegation=False)])
async def test_callback_cannot_add_undeclared_tool(host, options):
    config, store = host
    agent = await AgentBuilder.build(config)
    sid = store.new_session("task", workspace=config.workspace)
    async with agent.turn([], **options) as caps:
        tools = caps.execution_tools(Security(store, sid, caps.config), dispatch_child=ignore)
        assert tools.names() == caps.registry.names()
        assert "delegate_task" not in tools.names()
