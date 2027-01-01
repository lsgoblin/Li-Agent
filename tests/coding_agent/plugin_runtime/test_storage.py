"""HAR-10：真实加载、配置覆盖、状态隔离和会话恢复。"""

import asyncio
from dataclasses import replace
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.plugin_runtime.types import PluginDescriptor, PluginSource


@pytest.fixture
def env(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    for folder in (home, work):
        (folder / ".coding-agent/plugins").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    config = Config(api_key="unused", base_url="local", model="test", workspace=str(work),
                    session_dir=str(tmp_path / "sessions"), trust_project_extensions=True,
                    plugin_grants={"user:alpha": ("storage", "commands"), "user:beta": ("storage", "commands")})
    return home, work, config


def install(home, name="alpha", source=None, **metadata):
    path = home / ".coding-agent/plugins" / name
    path.with_suffix(".json").write_text(json.dumps(dict(
        id=name, version="1", api_version=1, capabilities=metadata.pop("capabilities", ["storage", "commands"]), **metadata)))
    path.with_suffix(".py").write_text(source or """
def register(ctx):
    ctx.commands.register(ctx.descriptor.id, "probe", lambda _: ctx)
""")


def settings(root, **by_id):
    (root / ".coding-agent/settings.json").write_text(json.dumps({"plugin_config": by_id}))


def context(caps, name="alpha"):
    return caps.extensions.plugins[name].commands[name].handler(None)


async def test_layer_order_and_plugin_namespaces(env):
    home, work, config = env
    for name in ("alpha", "beta"):
        install(home, name, config_keys=["limit"], config_defaults={"limit": 1}, config_types={"limit": "integer"})

    async def check(expected):
        agent = await AgentBuilder.build(config)
        async with agent.turn([]) as caps:
            assert dict(context(caps).config) == {"limit": expected}
            assert dict(context(caps, "beta").config) == {"limit": 1}

    await check(1)
    settings(home, alpha={"limit": 2, "private": "not declared"})
    settings(work, alpha={"limit": 3})
    await check(2)
    config = replace(config, trust_project_resources=True)
    await check(3)
    config = replace(config, preset_plugin_config={"alpha": {"limit": 4}})
    await check(4)
    config = replace(config, plugin_config={"alpha": {"limit": 5}})
    await check(5)
    assert not config.for_workspace(home).preset_plugin_config


@pytest.mark.parametrize("bad", [True, "synthetic-secret", None, 2.5, [], {}])
async def test_invalid_layer_does_not_load_or_leak(env, bad):
    home, work, config = env
    install(home, config_keys=["limit"], config_types={"limit": "integer"})
    install(home, "beta")
    settings(work, alpha={"limit": bad})
    agent = await AgentBuilder.build(replace(config, trust_project_resources=True))
    async with agent.turn([]) as caps:
        assert set(caps.extensions.plugins) == {"beta"}
        assert "alpha.limit" in str(caps.diagnostics) and "settings.json" in str(caps.diagnostics)
        assert "synthetic-secret" not in str(caps.diagnostics)


@pytest.mark.parametrize("bad", [dict(config_types={"n": "bad"}), dict(config_defaults={"other": 1}),
                                 dict(config_types={"n": "integer"}, config_defaults={"n": True})])
def test_invalid_declarations(bad):
    with pytest.raises(ValueError, match="alpha"):
        PluginDescriptor(id="alpha", source=PluginSource.USER, version="1", api_version=1,
                         config_keys=("n",), **bad)


async def test_state_scopes_and_revocation(env):
    home, work, config = env
    install(home)
    install(home, "beta")
    store = SessionStore(config.session_dir)
    sid = store.new_session("test", workspace=work)
    other = store.new_session("other", workspace=work)
    agent = await AgentBuilder.build(config)
    with store.claim(sid):
        async with agent.turn([]) as caps:
            saved = context(caps).storage
            for scope in ("global", "project", "session", "turn"):
                await saved.set(scope, "../key", [scope])
                assert await saved.get(scope, "../key") == [scope]
                assert await context(caps, "beta").storage.get(scope, "../key") is None
        with pytest.raises(PermissionError):
            await saved.set("session", "bad", True)
    with SessionStore(store.root).claim(sid):
        async with agent.turn([]) as caps:
            state = context(caps).storage
            assert await state.get("session", "../key") == ["session"]
            assert await state.get("turn", "../key") is None
            await state.delete("session", "../key")
            assert await state.get("session", "../key", "gone") == "gone"
            await state.set("session", "../key", 2)
    with store.claim(other):
        async with agent.turn([]) as caps:
            assert await context(caps).storage.get("session", "../key") is None
    second = work.parent / "second"
    second.mkdir()
    target = config.for_workspace(second)
    assert not target.plugin_grants
    agent = await AgentBuilder.build(replace(target, trust_project_extensions=True, plugin_grants=config.plugin_grants))
    async with agent.turn([]) as caps:
        state = context(caps).storage
        assert await state.get("global", "../key") == ["global"]
        assert await state.get("project", "../key") is None
        with pytest.raises(PermissionError):
            await state.get("session", "x")
        config.plugin_grants.clear()
        with pytest.raises(PermissionError):
            await state.set("global", "x", 1)


async def test_temporary_cancel_and_check_only(env):
    home, work, config = env
    install(home)
    store = MemorySessionStore(config.session_dir)
    sid = store.new_session("temp", workspace=work)
    agent = await AgentBuilder.build(config)
    with store.claim(sid):
        with pytest.raises(asyncio.CancelledError):
            async with agent.turn([]) as caps:
                state = context(caps).storage
                await state.set("turn", "x", 1)
                await state.set("session", "x", 2)
                raise asyncio.CancelledError
    with store.claim(sid):
        async with agent.turn([]) as caps:
            assert await context(caps).storage.get("turn", "x") is None
            assert await context(caps).storage.get("session", "x") == 2
        async with agent.turn([], activate=False) as caps:
            with pytest.raises(PermissionError):
                await context(caps).storage.set("session", "x", 3)
    assert not (home / ".coding-agent/storage").exists()
    assert not store.root.exists()


async def test_real_session_restores_state_on_new_host(env, monkeypatch):
    home, work, config = env
    log = work / "observed"
    install(home, source=f"""
from pathlib import Path
async def count(storage):
    n = await storage.get("session", "n", 0)
    await storage.set("session", "n", n + 1)
    with Path({str(log)!r}).open("a") as stream:
        print(n, file=stream)
def register(ctx):
    ctx.events.on("run_start", lambda _: count(ctx.storage))
""", capabilities=["storage", "events"])
    config = replace(config, plugin_grants={"user:alpha": ("storage", "events")})

    async def model(*args, **kwargs):
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    first = await app.run_task("initial", replace(config, context_token_budget=8001,
                                                  max_output_tokens=4000, context_safety_margin=4000))
    assert first.stop_reason == "context_overflow"
    script = """
import asyncio, sys
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from agent_ai.types import StreamEvent
async def model(*args, **kwargs):
    yield StreamEvent("text_delta", text="ok")
    yield StreamEvent("done", finish_reason="stop")
app.requests.stream_chat = model
config = Config(api_key="unused", base_url="local", model="test", workspace=sys.argv[1],
                session_dir=sys.argv[2], trust_project_extensions=True,
                plugin_grants={"user:alpha": ("storage", "events")})
assert asyncio.run(app.resume_task(sys.argv[3], config)).finished
"""
    subprocess.run([sys.executable, "-c", script, str(work), config.session_dir, first.session_id],
                   env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)}, check=True, timeout=15)
    await app.submit_turn(first.session_id, "followup", config)
    await app.run_task("unrelated", config)
    assert log.read_text().splitlines() == ["0", "1", "2", "0"]


async def test_storage_rejects_links_and_invalid_data(env):
    home, work, config = env
    install(home)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        state = context(caps).storage
        for value in (float("nan"), {1, 2}, "x" * 262145):
            with pytest.raises(ValueError):
                await state.set("project", "key", value)
        with pytest.raises(ValueError):
            await state.get("../", "key")
        folder = home / ".coding-agent/storage"
        try:
            folder.symlink_to(work, target_is_directory=True)
        except OSError:
            pytest.skip("无法创建目录链接")
        with pytest.raises(ValueError):
            await state.set("global", "key", 1)
        assert not (work / "alpha").exists()


async def test_borrowed_storage_is_per_turn_and_rechecks_config(env):
    home, work, config = env
    install(home, config_keys=["key"], config_types={"key": "string"})
    owner = await AgentBuilder.build(config)
    async with owner.turn([]) as caps:
        state = context(caps).storage
        await state.set("turn", "key", 1)
        async with (await AgentBuilder.build(config, caps.extensions)).turn([]) as nested:
            assert context(nested).storage is state
            assert await state.get("turn", "key") is None
            await state.set("turn", "key", 2)
        assert await state.get("turn", "key") == 1
        settings(home, alpha={"key": "changed"})
        with pytest.raises(PermissionError):
            await state.set("global", "key", 42)


def test_reload_with_new_type_cannot_keep_invalid_instance(env):
    from coding_agent.host.extensions import WorkspaceExtensions, refresh_chat_extension

    home, work, config = env
    settings(home, alpha={"limit": "wrong"})
    install(home, config_keys=["limit"])
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=work, reserved_commands=(), reload=True)
    old = group.plugins["alpha"]
    try:
        install(home, config_keys=["limit"], config_types={"limit": "integer"})
        group, issues = refresh_chat_extension(group, config, root=work, reserved_commands=(), reload=True)
        assert "alpha.limit" in str(issues)
        assert not old.active and not group.plugins and "alpha" not in group.commands
    finally:
        group.cleanup()


async def test_invalid_settings_and_corrupt_storage(env):
    home, work, config = env
    install(home, config_keys=["limit"])
    settings(home, alpha="wrong")
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert not caps.extensions.plugins
        assert "plugin_config.alpha" in str(caps.diagnostics)
    settings(home, alpha={})
    async with agent.turn([]) as caps:
        state = context(caps).storage
        await state.set("global", "item", {"n": 1})
        file, = (home / ".coding-agent/storage/alpha").glob("*.json")
        file.write_text("broken")
        with pytest.raises(ValueError, match="损坏"):
            await state.get("global", "item")


async def test_turn_state_expires_between_model_steps(env, monkeypatch):
    home, work, config = env
    log = work / "steps"
    install(home, source=f"""
from pathlib import Path
def register(ctx):
    async def observe(event):
        previous = await ctx.storage.get("turn", "step")
        with Path({str(log)!r}).open("a") as stream:
            print(event.kind, previous, file=stream)
        if event.kind == "turn_start":
            await ctx.storage.set("turn", "step", event.step)
    ctx.events.on("turn_start", observe)
    ctx.events.on("turn_end", observe)
""", capabilities=["storage", "events"])
    config = replace(config, plugin_grants={"user:alpha": ("storage", "events")})

    async def model(messages, *args, **kwargs):
        if messages[-1]["role"] == "user":
            yield StreamEvent("tool_call", tool_call_id="read", tool_name="read", tool_args_raw='{"path":"steps"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    assert (await app.run_task("two steps", config)).finished
    assert log.read_text().splitlines() == ["turn_start None", "turn_end 1", "turn_start None", "turn_end 2"]


def test_manifest_default_change_reloads_and_isolates_nested_values(env):
    from coding_agent.host.extensions import WorkspaceExtensions, refresh_chat_extension

    home, work, config = env
    group = WorkspaceExtensions()
    try:
        for value in (True, 1):
            install(home, config_keys=["options"], config_defaults={"options": {"value": value}})
            group, _ = refresh_chat_extension(group, config, root=work, reserved_commands=(), reload=True)
            ctx = group.commands["alpha"].handler(None)
            assert ctx.config["options"]["value"] is value
            ctx.config["options"]["value"] = "mutated"
            assert group.plugins["alpha"].config_snapshot["options"]["value"] is value
            assert group.plugins["alpha"].descriptor.config_defaults["options"]["value"] is value
    finally:
        group.cleanup()


async def test_old_task_cannot_access_next_turn(env):
    from coding_agent.host.storage import end_turn_state

    home, _, config = env
    install(home)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        storage = context(caps).storage
        ready = asyncio.Event()

        async def late():
            await ready.wait()
            with pytest.raises(PermissionError):
                await storage.get("turn", "id")
            with pytest.raises(PermissionError):
                await storage.set("turn", "id", "stale")

        task = asyncio.create_task(late())
        end_turn_state()
        await storage.set("turn", "id", "next")
        ready.set()
        await task
        assert await storage.get("turn", "id") == "next"
