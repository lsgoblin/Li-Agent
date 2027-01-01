"""角色绑定、恢复和手动新建的故障边界。"""

import asyncio
from dataclasses import replace
from io import StringIO
from pathlib import Path

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.subagent.api import list_children
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


@pytest.fixture
def setup(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    path = home / ".coding-agent/presets"
    path.mkdir(parents=True)
    cfg = replace(configuration(tmp_path), fallback_models=("other",))
    seen = []

    async def stream(messages, schemas, *, model, **_):
        seen.append((model, user_task(messages), {s["function"]["name"] for s in schemas}))
        if user_task(messages) == "parent" and not results(messages):
            yield tool("delegate_task", role="review", model="other", task="check")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        yield StreamEvent("text_delta", text="ROLE_RESULT")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    return cfg, path, seen


@pytest.mark.parametrize("storage", [MemorySessionStore, SessionStore])
async def test_reopen_and_revoke(setup, storage):
    cfg, path, seen = setup
    store = storage(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    options = dict(choose_child_approval=unexpected_approval, on_update=lambda _: None)
    original = path / "review.toml"
    original.write_text('model="other"\nallowed_tools=["read"]')
    result = await app.send_child(parent, None, "check", cfg, role="review", model=cfg.model, store=store, **options)
    assert result.ok and result.meta["model_source"] == "explicit"
    child = result.meta["child_session_id"]
    policy = store.snapshot(child).header["delegation_scope"]
    assert policy["permissions"] == "read-only" and policy["tools"] == ["read"]
    if storage is SessionStore:
        store = storage(cfg.session_dir)
    await app.switch_model(parent, "other", cfg, store=store)
    assert (await app.send_child(parent, child, "again", cfg, store=store, **options)).ok
    assert seen == [(cfg.model, "check", {"read"})] * 2
    before = store.load(child)
    with pytest.raises(ValueError, match="绑定"):
        await app.switch_model(child, "other", cfg, store=store)
    with pytest.raises(ValueError):
        await app.send_child(parent, child, "new role", cfg, store=store, role="coding", **options)
    for current in (replace(cfg, disabled_subagent_roles=("review",)),
                    replace(cfg, subagent_models=("other",))):
        assert not (await app.send_child(parent, child, "again", current, store=store, **options)).ok
    original.write_text('role="changed"')
    assert not (await app.send_child(parent, child, "again", cfg, store=store, **options)).ok
    with pytest.raises(ValueError):
        await app.submit_turn(child, "solo", cfg, store=store)
    assert len(seen) == 2 and store.load(child) == before
    assert (await list_children(store, parent, child))[0]["turn"] == 2


async def test_revoked_project_role_never_reuses_prior_prompt(setup):
    cfg, _, seen = setup
    project = Path(cfg.workspace) / ".coding-agent/presets"
    project.mkdir(parents=True)
    definition = project / "inspect.toml"
    definition.write_text('role="RESTRICT"\nread_only=true')
    trusted = replace(cfg, trust_project_resources=True)
    store = MemorySessionStore()
    parent = app.new_delegation_parent(trusted, store)
    options = dict(store=store, choose_child_approval=unexpected_approval, on_update=lambda _: None)
    result = await app.send_child(parent, None, "check", trusted, role="inspect", **options)
    child = result.meta["child_session_id"]
    assert seen == [(cfg.model, "check", {"read"})]
    assert not (await app.send_child(parent, child, "again", cfg, **options)).ok
    with pytest.raises(ValueError):
        app.session_config(replace(trusted, disabled_plugins=("builtin.subagent",)), store, child)
    definition.unlink()
    retry = await app.send_child(parent, child, "again", trusted, **options)
    assert not retry.ok and "角色不存在" in retry.content and len(seen) == 1


@pytest.mark.parametrize("storage", [MemorySessionStore, SessionStore])
@pytest.mark.parametrize("manual", [True, False])
async def test_profile_redelivery_once_without_model(setup, storage, manual, monkeypatch):
    cfg, path, seen = setup
    store = storage(cfg.session_dir)
    original = store.append_step

    def interrupt(sid, state, **kwargs):
        if not store.delegated_from(sid) and state.step and store.pending(sid):
            raise asyncio.CancelledError
        return original(sid, state, **kwargs)

    monkeypatch.setattr(store, "append_step", interrupt)
    with pytest.raises(asyncio.CancelledError):
        if manual:
            parent = app.new_delegation_parent(cfg, store)
            await app.send_child(parent, None, "check", cfg, store=store, role="review", model="other",
                                 choose_child_approval=unexpected_approval, on_update=lambda _: None)
        else:
            await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    monkeypatch.setattr(store, "append_step", original)
    if storage is SessionStore:
        store = storage(cfg.session_dir)
    parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
    assert store.pending(parent) and store.load(child).finished
    before = len(seen)
    with pytest.raises(ValueError):
        await app.deliver_child(parent, child, replace(cfg, disabled_subagent_roles=("review",)), store=store)
    assert await app.deliver_child(parent, child, cfg, store=store)
    assert not await app.deliver_child(parent, child, cfg, store=store)
    assert len(seen) == before
    final = store.load(parent)
    assert final.finished == manual and len(results(final.messages)) == 1
    assert all(word in results(final.messages)[0] for word in ("other", "review", "ROLE_RESULT"))


@pytest.mark.parametrize("full_screen", [False, True])
async def test_start_in_new_chat_then_toggle(setup, monkeypatch, full_screen):
    cfg, _, seen = setup
    store = SessionStore(cfg.session_dir)
    monkeypatch.setenv("TERM", "xterm-256color")
    screen, history = StringIO(), StringIO()
    monkeypatch.setattr(cli, "console", Console(file=history, width=140, force_terminal=True, color_system=None))
    output = Vt100_Output(screen, lambda: Size(rows=45, columns=140), term="xterm-256color", enable_cpr=False)

    async def shown(text):
        async with asyncio.timeout(7):
            while text not in screen.getvalue() and text not in history.getvalue():
                await asyncio.sleep(.02)

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        chat = asyncio.create_task(cli.chat(cfg, full_screen=full_screen))
        try:
            pipe.send_text("/subagents auto off\r")
            await shown("自动委派已关闭")
            pipe.send_text("/subagents start review --model other only  read\r")
            await shown("ROLE_RESULT")
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            pipe.send_text(f"/subagents show {child}\r")
            await shown("第 1/1 轮")
            pipe.send_text("next\r")
            async with asyncio.timeout(6):
                while len(seen) < 2 or not store.load(parent).finished:
                    await asyncio.sleep(.02)
            pipe.send_text("/subagents auto on\r")
            await shown("自动委派已开启")
            pipe.send_text("/exit\r")
            await asyncio.wait_for(chat, 6)
            assert seen[0] == ("other", "only  read", {"read"})
            assert seen[1][0] == cfg.model and "delegate_task" not in seen[1][2]
        finally:
            chat.cancel()
            await asyncio.gather(chat, return_exceptions=True)
