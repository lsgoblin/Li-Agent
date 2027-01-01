"""从实际委派边界检查管理操作，不把离线响应当作模型能力验收。"""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent
from agent_core.tools import ToolPersistenceError
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.entry.subagents import manage
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent.api import list_children, stop_child
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


@pytest.fixture(params=[SessionStore, MemorySessionStore])
def host(request, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = configuration(tmp_path)
    return cfg, request.param(cfg.session_dir)


async def test_stop_one_and_reopen(host, monkeypatch):
    cfg, store = host
    waiting, closed = asyncio.Event(), asyncio.Event()
    ids = {}

    async def stream(messages, schemas, **_):
        task = user_task(messages)
        if task == "child-A":
            try:
                waiting.set()
                await asyncio.Future()
            finally:
                closed.set()
        if task in ("A", "B") and not results(messages):
            yield tool("delegate_task", task="child-" + task)
        elif task == "child-B" and not results(messages):
            yield tool("write", path="out", content="ok")
        else:
            yield StreamEvent("text_delta", text="ok sk-private" if task == "child-B" else "finished")
            yield StreamEvent("done", finish_reason="stop")
            return
        yield StreamEvent("done", finish_reason="tool_calls")

    def observe(event):
        if event.kind == "tool_update":
            ids[event.session_id] = event.data["result"].meta["child_session_id"]

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    options = dict(store=store, on_event=observe, choose_child_approval=unexpected_approval)
    turn = asyncio.create_task(app.run_task("A", cfg, **options))
    try:
        await asyncio.wait_for(waiting.wait(), 5)
        (parent, child), = ids.items()
        other = (await app.run_task("B", cfg, **options)).session_id
        assert not await stop_child(store, other, child)
        with pytest.raises(ValueError):
            await list_children(store, other, child)
        row, = await list_children(store, parent)
        assert row["status"] == "running" and not row["delivered"]
        assert not closed.is_set()
        assert await asyncio.wait_for(stop_child(store, parent, child), 5)
        assert closed.is_set()
        with store.claim(child):
            assert store.load(child).stop_reason == "cancelled"
        state = await asyncio.wait_for(turn, 5)
        assert state.finished and "已单独停止" in results(state.messages)[0]
        if type(store) is SessionStore:
            store = SessionStore(cfg.session_dir)
        row, = await list_children(store, parent, child)
        assert row["status"] == row["stop_reason"] == "cancelled" and row["delivered"]
        assert not await stop_child(store, parent, child)
        assert [row] == await list_children(store, parent)
        done, = await list_children(store, other)
        assert done["status"] == "done" and done["body"] == "ok [REDACTED]"
        assert done["step"] == 1 and done["call_id"] == "call-delegate_task"
        assert "out" in done["changes"] and done["tests"] is done["unresolved"] is None
        assert done["elapsed_ms"] >= 0 and done["evidence"].startswith(ids[other] + "#")
        assert "sk-private" not in str(store.snapshot(other))
        assert not await stop_child(store, other, ids[other])
        assert not await app.deliver_child(other, ids[other], cfg, store=store)
    finally:
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)


@pytest.mark.parametrize("point", ("before_result", "before_checkpoint", "mixed", "restricted"))
async def test_delivery_after_interruption(host, monkeypatch, point):
    cfg, store = host
    calls = []

    async def stream(messages, schemas, **_):
        task = user_task(messages)
        calls.append(task)
        if task == "parent" and not results(messages):
            yield tool("delegate_task", task="child")
            if point == "mixed":
                yield tool("write", path="never", content="no")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="child result" if task == "child" else "finished")
            yield StreamEvent("done", finish_reason="stop")

    original = store.record_delegation

    def record(*args, **kwargs):
        if point == "before_result" and "result" in kwargs:
            raise asyncio.CancelledError
        original(*args, **kwargs)

    def interrupt(event):
        if event.kind == "tool_end":
            raise asyncio.CancelledError

    monkeypatch.setattr(store, "record_delegation", record)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with pytest.raises(asyncio.CancelledError):
        await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval, on_event=interrupt)
    monkeypatch.setattr(store, "record_delegation", original)
    if type(store) is SessionStore:
        store = SessionStore(cfg.session_dir)
    parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
    row, = await list_children(store, parent)
    assert row["status"] == "done" and not row["delivered"]
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    if point == "mixed":
        with pytest.raises(ValueError, match="批工具"):
            await app.deliver_child(parent, child, cfg, store=store)
        assert store.pending(parent) and not (Path(cfg.workspace) / "never").exists()
        return
    with pytest.raises(ValueError, match="授权已变化"):
        await app.deliver_child(parent, child, replace(cfg, disabled_plugins=("builtin.subagent",)), store=store)
    with pytest.raises(ValueError):
        await app.deliver_child(parent, parent, cfg, store=store)
    assert store.pending(parent)
    assert chat.check_open(store, parent).stop_reason == "interrupted_tools"
    if point == "restricted":
        async def deny_result(extensions, kind, **data):
            return kind != "after_tool_call"

        monkeypatch.setattr("coding_agent.plugin_runtime.hooks.decide", deny_result)
        assert await app.deliver_child(parent, child, cfg, store=store)
        if type(store) is SessionStore:
            store = SessionStore(cfg.session_dir)
        row, = await list_children(store, parent, child)
        assert row["delivered"] and not row["reusable"] and row["body"] is None
        assert "策略隐藏" in results(store.load(parent).messages)[0]
        assert "child result" not in await manage([child], store, parent, cfg, None)
        assert calls == ["parent", "child"]
        return
    assert await app.deliver_child(parent, child, cfg, store=store)
    assert not await app.deliver_child(parent, child, cfg, store=store)
    assert calls == ["parent", "child"]
    restored = await app.resume_task(parent, cfg, store=store, choose_child_approval=unexpected_approval)
    assert restored.finished and calls == ["parent", "child", "parent"]
    assert len(results(restored.messages)) == 1 and "child result" in results(restored.messages)[0]
    assert (await list_children(store, parent))[0]["delivered"]


@pytest.mark.parametrize("placeholder", ["a", "test"])
async def test_redaction_preserves_schema_and_session_ids(host, monkeypatch, placeholder):
    cfg, store = host
    cfg = replace(cfg, api_key=placeholder)
    events = []

    async def stream(messages, schemas, **_):
        if user_task(messages) == "parent" and not results(messages):
            yield tool("delegate_task", task="child")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text=placeholder + " sk-hidden")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("parent", cfg, store=store, on_event=events.append,
                               choose_child_approval=unexpected_approval)
    parent = state.session_id
    child, = set(store.list_sessions()) - {parent}
    result, = [e.data["result"] for e in events if e.kind == "tool_end"]
    assert result.ok
    saved = store.snapshot(parent).header["delegations"][child]["result"]
    assert saved == result.meta["delegation_result"]
    assert saved["tests"] is None and saved["body"] == "[REDACTED] [REDACTED]"
    row, = await list_children(store, parent, secrets=(placeholder,))
    assert row["parent_session_id"] == parent and row["child_session_id"] == child
    assert row["call_id"] == "call-delegate_task" and row["status"] == "done"
    assert "[REDACTED] [REDACTED]" in await manage([child], store, parent, cfg, None)


@pytest.mark.parametrize("phase", ["call_id", "result"])
async def test_failed_journal_blocks_parent_and_preserves_pending(host, monkeypatch, phase):
    cfg, store = host
    original = store.record_delegation
    seen = []

    def fail(*args, **kwargs):
        if phase in kwargs:
            raise OSError("private failure")
        original(*args, **kwargs)

    async def stream(messages, schemas, **_):
        seen.append(user_task(messages))
        if len(seen) == 1:
            yield tool("delegate_task", task="child")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    monkeypatch.setattr(store, "record_delegation", fail)
    with pytest.raises(ToolPersistenceError) as error:
        await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    assert "private" not in str(error.value)
    parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
    assert seen == (["parent"] if phase == "call_id" else ["parent", "child"])
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    if phase == "result":
        row, = await list_children(store, parent)
        assert not row["delivered"] and row["body"] is None
        monkeypatch.setattr(store, "record_delegation", original)
        assert await app.deliver_child(parent, child, cfg, store=store)
        assert len(results(store.load(parent).messages)) == 1


async def test_long_result_paging_and_stable_readback(host, monkeypatch):
    cfg, store = host
    body = "first" + "长" * 1590 + "sk-secret" + "尾页"

    async def stream(messages, schemas, **_):
        if user_task(messages) == "parent" and not results(messages):
            yield tool("delegate_task", task="child")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text=body)
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    parent = (await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)).session_id
    child, = set(store.list_sessions()) - {parent}
    args = store, parent, cfg, None
    page1 = await manage([child], *args)
    page2 = await manage([child, "2"], *args)
    assert "正文 1/2" in page1 and "正文 2/2" in page2 and "尾页" in page2
    assert page1 == await manage([child], *args)
    assert "sk-secret" not in page1 + page2
    with pytest.raises(ValueError, match="页码"):
        await manage([child, "3"], *args)


async def test_legacy_child_has_no_delivery_authority(host):
    cfg, store = host
    parent = store.new_session("root", workspace=cfg.workspace)
    child = store.new_session("child", workspace=cfg.workspace, delegated_from=parent)
    row, = await list_children(store, parent)
    assert row["status"] == "unknown" and row["call_id"] is row["delivered"] is None
    with pytest.raises(ValueError):
        await app.deliver_child(parent, child, cfg, store=store)


async def test_interrupted_child_needs_explicit_resume_before_delivery(host, monkeypatch):
    cfg, store = host
    original = store.record_delegation
    calls = []

    def lose_worker(*args, **kwargs):
        original(*args, **kwargs)
        raise asyncio.CancelledError

    async def stream(messages, schemas, **_):
        calls.append(user_task(messages))
        if calls == ["parent"]:
            yield tool("delegate_task", task="child")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="recovered")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(store, "record_delegation", lose_worker)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with pytest.raises(asyncio.CancelledError):
        await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    monkeypatch.setattr(store, "record_delegation", original)
    parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
    row, = await list_children(store, parent)
    assert row["status"] == "unknown" and not row["delivered"]
    with pytest.raises(ValueError, match="禁止补交"):
        await app.deliver_child(parent, child, cfg, store=store)
    assert calls == ["parent"]
    assert (await app.resume_task(child, cfg, store=store)).finished
    marker = Path.home() / ".coding-agent" / ("STOP-" + parent)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    with pytest.raises(PermissionError):
        await app.deliver_child(parent, child, cfg, store=store)
    assert store.pending(parent)
    marker.unlink()
    assert "已补交" in await manage(["deliver", child], store, parent, cfg, None)
    assert "无需重复追加" in await manage(["deliver", child], store, parent, cfg, None)
    assert "recovered" in results(chat.check_open(store, parent).messages)[0]
    assert calls == ["parent", "child"]


@pytest.mark.parametrize("operation", ["stop", "deliver"])
async def test_show_arguments_never_dispatch_an_action(host, operation, monkeypatch):
    from coding_agent.plugins.entry import subagents

    cfg, store = host
    def unexpected(*args, **kwargs):
        pytest.fail("show must only inspect records")
    monkeypatch.setattr(subagents, "deliver_child", unexpected)
    monkeypatch.setattr(subagents.interface("builtin.subagent"), "stop_child", unexpected)
    with pytest.raises(ValueError, match="show ID"):
        await manage(["show", operation, "child-id"], store, "parent", cfg, None)
