import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.extensions import ExtensionRuntime
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.plugin_runtime import PluginDescriptor, PluginSource
from coding_agent.host.permissions import authorized
from tests.coding_agent.test_approval import paused


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return Config(api_key="hidden-key", model="test", base_url="local", workspace=str(tmp_path))


def test_grants_require_project_and_source(config, tmp_path, caplog):
    caplog.set_level("INFO")
    desc = PluginDescriptor(id="demo", source=PluginSource.PROJECT, version="1", api_version=1,
                            capabilities=("tools",))
    config = replace(config, plugin_grants={"project:demo": ("tools",)})
    assert not authorized(desc, config, tmp_path)
    config = replace(config, trust_project_extensions=True)
    assert authorized(desc, config, tmp_path)
    assert not authorized(replace(desc, source=PluginSource.USER), config, tmp_path)
    assert not authorized(replace(desc, capabilities=("hooks",)), config, tmp_path)
    assert not config.for_workspace(tmp_path / "other").plugin_grants
    assert "project:demo" in caplog.text and "hidden-key" not in caplog.text


@pytest.mark.parametrize("result", [False, None, 1, RuntimeError("secret"), asyncio.CancelledError()])
async def test_guard_denies_before_write(config, tmp_path, result, caplog):
    runtime = ExtensionRuntime(root=tmp_path, active=True)

    async def guard(name):
        assert name == "write"
        if isinstance(result, BaseException):
            raise result
        return result

    runtime.guards.append(guard)
    agent = await AgentBuilder.build(config, runtime)
    async with agent.turn([]) as caps:
        call = caps.registry.get("write").execute(path="sentinel", content="secret")
        if isinstance(result, asyncio.CancelledError):
            with pytest.raises(asyncio.CancelledError):
                await call
        else:
            assert not (await call).ok
    assert not (tmp_path / "sentinel").exists() and "secret" not in caplog.text


async def test_read_only_blocks_approval_and_delegation(config, tmp_path):
    config = replace(config, read_only=True, discovery_tools=True)
    agent = await AgentBuilder.build(config)
    async with agent.turn([], delegation=True) as caps:
        assert set(caps.registry.names()) == {"read", "grep", "find", "ls"}
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    details = await app.approval_details(sid, config, store=store)
    with pytest.raises(ValueError, match="权限"):
        await app.decide_approval(sid, details["token"], "approve", config, store=store)
    assert not (tmp_path / "approved.txt").exists()
    assert (await app.approval_details(sid, config, store=store))["token"] == details["token"]


async def test_approval_rechecks_after_tool_start(config, tmp_path, monkeypatch):
    from coding_agent.core.skill_settings import remember_project_trust
    from tests.coding_agent.plugin_runtime.test_discovery import plugin
    marker = tmp_path / "imported"
    plugin(tmp_path, f"""from pathlib import Path
Path({str(marker)!r}).touch()
def register(ctx):
    ctx.hooks.register("before_tool", lambda name: True)
""", capabilities=["hooks"])
    config = replace(config, plugin_grants={"project:demo": ("hooks",)})
    remember_project_trust(tmp_path, True, extensions=True)
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    details = await app.approval_details(sid, config, store=store)
    with pytest.raises(ValueError):
        await app.decide_approval(sid, "stale", "approve", config, store=store)
    assert not marker.exists()

    def revoke(event):
        if event.kind == "tool_start":
            remember_project_trust(tmp_path, False, extensions=True)

    async def resume(task, config, store, initial, **kwargs):
        return initial

    monkeypatch.setattr(app, "_execute", resume)
    state = await app.decide_approval(sid, details["token"], "approve", config, store=store, on_event=revoke)
    assert marker.exists() and not (tmp_path / "approved.txt").exists()
    assert "授权已失效" in state.messages[-1]["content"]


async def test_turn_ends_while_guard_is_waiting(config, tmp_path):
    entered, resume = asyncio.Event(), asyncio.Event()

    async def guard(name):
        entered.set()
        await resume.wait()
        return True

    owner = ExtensionRuntime(root=tmp_path, active=True, guards=[guard])
    agent = await AgentBuilder.build(config, owner)
    async with agent.turn([]) as caps:
        task = asyncio.create_task(caps.registry.get("write").execute(path="late", content="no"))
        await asyncio.wait_for(entered.wait(), timeout=2)
    resume.set()
    assert not (await task).ok and not (tmp_path / "late").exists()
    assert owner.active
    owner.cleanup()
