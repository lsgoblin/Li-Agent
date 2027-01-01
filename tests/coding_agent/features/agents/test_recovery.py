"""在会话落盘边界中断，检查只读核对、补交和不可重放性。"""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from threading import Event

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent import api as subagent
from tests.coding_agent.test_delegation import configuration, results, tool, user_task


ITEMS = [dict(item_id=name, role=name, task=name) for name in ("explore", "review")]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = replace(configuration(tmp_path), model_max_retries=0, max_parallel_calls=2)
    requests = []

    async def stream(messages, schemas, **options):
        name = user_task(messages)
        requests.append(name)
        yield StreamEvent("text_delta", text="private-" + name)
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    return cfg, requests


@pytest.mark.parametrize("storage", [MemorySessionStore, SessionStore])
@pytest.mark.parametrize("failure", ["result", "snapshot", "hidden", "deny_at_delivery"])
async def test_reopen_incomplete_group(setup, monkeypatch, storage, failure):
    cfg, requests = setup
    store = storage(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    append = store._append_record

    def interrupt(sid, end, record):
        if sid == parent and ("delegation" if failure == "result" else "state") in record:
            raise OSError("simulated")
        append(sid, end, record)

    async def deny(extensions, kind, **kwargs):
        return kind != "after_tool_call"

    monkeypatch.setattr(store, "_append_record", interrupt)
    if failure == "hidden":
        monkeypatch.setattr("coding_agent.plugin_runtime.hooks.decide", deny)
    with pytest.raises(OSError, match="simulated"):
        await app.send_group(parent, ITEMS, cfg, store=store)
    monkeypatch.setattr(store, "_append_record", append)
    if storage is SessionStore:
        store = SessionStore(cfg.session_dir)
    before = list(requests)
    view, = await app.list_groups(parent, cfg, store=store)
    assert view["status"] == "blocked" and not view["delivered"]
    gid = view["group_id"]
    restricted = replace(cfg, disabled_plugins=("builtin.agents",))
    with pytest.raises(PermissionError, match="builtin.agents"):
        await app.deliver_group(parent, gid, restricted, store=store)
    assert store.pending(parent) and requests == before
    assert await app.list_groups(parent, restricted, store=store) == [view]
    assert not await app.stop_group(store, parent, gid)
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    with pytest.raises(ValueError):
        await app.deliver_child(parent, view["items"][0]["child_session_id"], cfg, store=store)
    with pytest.raises(ValueError):
        await app.deliver_group(parent, gid, replace(cfg, disabled_subagent_roles=("explore",)), store=store)
    if failure == "result":
        with pytest.raises(ValueError):
            await app.deliver_group(parent, gid, cfg, store=store)
        assert store.pending(parent)
    else:
        if failure == "deny_at_delivery":
            monkeypatch.setattr("coding_agent.plugin_runtime.hooks.decide", deny)
        assert await app.deliver_group(parent, gid, cfg, store=store)
        assert not await app.deliver_group(parent, gid, cfg, store=store)
        after, = await app.list_groups(parent, cfg, store=store)
        assert after["status"] == "succeeded" and after["delivered"]
        assert len(results(store.load(parent).messages)) == 2
        if failure != "snapshot":
            assert "private-" not in str(after) + str(store.snapshot(parent))
            assert all(not r["body"] and not r["reusable"] for r in await subagent.list_children(store, parent))
    assert requests == before


async def test_stop_with_pending_child_waits_for_disk_and_keeps_batch(setup, monkeypatch):
    cfg, requests = setup
    store = SessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    entered, release = Event(), Event()
    original = store.begin_tools

    def pause(sid, state):
        original(sid, state)
        entered.set()
        assert release.wait(8)

    async def stream(messages, schemas, **options):
        task = user_task(messages)
        requests.append(task)
        if task == "review":
            await asyncio.Future()
        yield tool("read", path="unused")
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(store, "begin_tools", pause)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    turn = asyncio.create_task(app.send_group(parent, ITEMS, cfg, store=store))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        view, = await app.list_groups(parent, cfg, store=store)
        assert view["status"] == "running"
        gid = view["group_id"]
        child = view["items"][0]["child_session_id"]
        stop = asyncio.create_task(app.stop_group(store, parent, gid, "explore"))
        assert not (await asyncio.wait([stop], timeout=.08))[0]
        for sid in (parent, child):
            with pytest.raises(RuntimeError), store.claim(sid):
                pytest.fail("在途写入未完成时不应释放锁")
        release.set()
        assert await asyncio.wait_for(stop, 5)
        assert (await asyncio.wait_for(turn, 5))["status"] == "blocked"
        store = SessionStore(cfg.session_dir)
        before = list(requests)
        for sid in (parent, child):
            with store.claim(sid):
                assert store.pending(sid)
            with pytest.raises(UncertainSessionError):
                await app.resume_task(sid, cfg, store=store)
        with pytest.raises(ValueError):
            await app.deliver_group(parent, gid, cfg, store=store)
        assert requests == before
    finally:
        release.set()
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)


@pytest.mark.parametrize("corrupt", ["version", "step", "duplicate", "turn", "group", "wrong_child",
                                     "order", "body", "tokens", "missing"])
async def test_bad_parent_log_rejected(setup, corrupt):
    cfg, _ = setup
    store = MemorySessionStore()
    parent = app.new_delegation_parent(cfg, store)
    await app.send_group(parent, ITEMS, cfg, store=store)
    _, records = store._read_records(parent)
    group = next(r["delegation_group"] for r in records if "delegation_group" in r)
    result = next(r["delegation"] for r in records if "delegation" in r)
    state = records[-1]["state"]
    if corrupt in ("version", "step"):
        group[corrupt] += 1
    elif corrupt == "duplicate":
        group["items"][1] = deepcopy(group["items"][0])
    elif corrupt == "turn":
        result["member"]["turn"] += 1
    elif corrupt == "group":
        result["member"]["group_id"] = "0" * 32
    elif corrupt == "wrong_child":
        result["result"]["evidence"] = parent + "#2"
    elif corrupt == "order":
        state["messages"][1:] = state["messages"][:0:-1]
    elif corrupt == "body":
        state["messages"][1]["content"] = "replacement"
    elif corrupt == "tokens":
        state["tokens_in"] = 1
    elif corrupt == "missing":
        records.pop(-2)
    with pytest.raises((ValueError, UncertainSessionError)):
        store._parse(parent, b"".join(json.dumps(r).encode() + b"\n" for r in records))


async def test_child_evidence_conflict_isolated(setup):
    cfg, _ = setup
    store = MemorySessionStore()
    parent = app.new_delegation_parent(cfg, store)
    group = await app.send_group(parent, ITEMS, cfg, store=store)
    child = group["items"][0]["child_session_id"]
    store._logs[child] = store._logs[child].replace(b"private-explore", b"unrelated")
    view, = await app.list_groups(parent, cfg, store=store)
    assert view["status"] == "blocked" and view["items"][0]["body"] is None
    assert view["items"][1]["body"] == "private-review"
    row, = await subagent.list_children(store, parent, child)
    assert not row["reusable"] and not row["body"]
    assert not await app.stop_group(store, parent, group["group_id"])


async def test_duplicate_receipt_and_wrong_group_are_not_appended(setup, monkeypatch):
    cfg, requests = setup
    store = SessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    save = store.record_delegation

    def repeated(sid, child, *, member, result):
        save(sid, child, member=member, result=result)
        before = store.snapshot(sid)
        save(sid, child, member=member, result=result)
        with pytest.raises(ValueError):
            save(sid, child, member=dict(member, group_id="wrong"), result=result)
        with pytest.raises(ValueError):
            save(sid, child, member=member, result=dict(result, elapsed_ms=result["elapsed_ms"] + 1))
        assert before == store.snapshot(sid)

    monkeypatch.setattr(store, "record_delegation", repeated)
    group = await app.send_group(parent, ITEMS, cfg, store=store)
    assert group["status"] == "succeeded" and len(requests) == 2
    _, records = store._read_records(parent)
    assert sum("delegation" in row for row in records) == 2


async def test_simulated_crash_before_first_launch(setup, monkeypatch):
    cfg, requests = setup
    store = SessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    begin = store.begin_group

    def crash(*args):
        begin(*args)
        raise OSError("simulated")

    monkeypatch.setattr(store, "begin_group", crash)
    with pytest.raises(OSError, match="simulated"):
        await app.send_group(parent, ITEMS, cfg, store=store)
    store = SessionStore(cfg.session_dir)
    view, = await app.list_groups(parent, cfg, store=store)
    assert view["status"] == "blocked"
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    for item in view["items"]:
        with pytest.raises(ValueError, match="禁止单独重放"):
            await app.resume_task(item["child_session_id"], cfg, store=store)
    assert not requests
