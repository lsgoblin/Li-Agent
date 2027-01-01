"""离线控制派发、故障和取消边界。真实模型另见 test_agents_live。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent, Usage
from coding_agent.host import runtime as app
from coding_agent.plugins.entry.run_input import subagent_args
from coding_agent.plugins.entry.subagents import group_items, manage
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import security_report
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent import api as subagent
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


ITEMS = [dict(item_id=name, role=role, task=name) for name, role in
         (("map", "explore"), ("risk", "review"), ("docs", "plan"))]


@pytest.fixture(params=[SessionStore, MemorySessionStore])
def host(request, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    cfg = replace(configuration(tmp_path), auto_delegate=False, security_audit=True, max_parallel_calls=2,
                  model_max_retries=0, fallback_models=("other",))
    store = request.param(cfg.session_dir)
    return cfg, store, app.new_delegation_parent(cfg, store)


async def ok(messages, schemas, **options):
    yield StreamEvent("text_delta", text="answer-" + user_task(messages))
    yield StreamEvent("done", finish_reason="stop")


def reopen(cfg, store):
    return SessionStore(cfg.session_dir) if type(store) is SessionStore else store


async def test_resume_detached_turn_keeps_delivered_group_evidence(host, monkeypatch):
    cfg, store, parent = host
    monkeypatch.setattr(app.requests, "stream_chat", ok)
    group = await app.send_group(parent, ITEMS[:1], cfg, store=store)
    child = group["items"][0]["child_session_id"]

    async def read_once(*args, **options):
        yield tool("read", path="missing.txt")
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", read_once)
    state = await app.submit_turn(child, "independent", replace(cfg, max_steps=1), store=store)
    assert state.stop_reason == "max_steps"
    store = reopen(cfg, store)
    monkeypatch.setattr(app.requests, "stream_chat", ok)
    resumed = await app.resume_task(child, replace(cfg, max_steps=5), store=store)
    assert resumed.finished
    await app.submit_turn(child, "another turn", cfg, store=store)
    store = reopen(cfg, store)
    assert await app.list_groups(parent, cfg, store=store) == [group]
    row, = await subagent.list_children(store, parent, child)
    assert row["body"] == group["items"][0]["body"] and not row["reusable"]
    assert "independent" not in str(store.load(parent).messages)


async def test_groups_on_existing_parent_do_not_recount_child_usage(host, monkeypatch):
    cfg, store, _ = host

    async def stream(messages, schemas, **options):
        yield StreamEvent("text_delta", text="local")
        yield StreamEvent("usage", usage=Usage(prompt_tokens=11, completion_tokens=7))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    parent = (await app.run_task("original", cfg, store=store)).session_id
    first = await app.send_group(parent, ITEMS[:2], cfg, store=store)
    second = await app.send_group(parent, ITEMS[:2], cfg, store=store)
    store = reopen(cfg, store)
    assert [first, second] == await app.list_groups(parent, cfg, store=store)
    assert first["group_id"] != second["group_id"] and [first["step"], second["step"]] == [2, 3]
    state = store.load(parent)
    assert (state.step, state.tokens_in, state.tokens_out) == (3, 11, 7)
    assert len(store.metrics(parent)) == 1 and len(results(state.messages)) == 4
    report = security_report(store, parent)
    assert report["model"] == 5 and report["tool"] == 4 and len(report["children"]) == 4
    follow = await app.submit_turn(parent, "next", cfg, store=store)
    assert (follow.step, follow.tokens_in, follow.tokens_out) == (4, 22, 14)


async def test_bounded_reverse_completion_and_reuse(host, monkeypatch):
    cfg, store, parent = host
    started, ended, running = [], [], set()
    ready = asyncio.Event()
    release = asyncio.Event()

    async def stream(messages, schemas, **options):
        name = user_task(messages)
        assert {s["function"]["name"] for s in schemas} <= {"read", "read_image", "find", "grep", "ls"}
        if name == "risk":
            assert options["model"] == "other"
        running.add(name)
        started.append(name)
        if len(running) == 2:
            ready.set()
        if name == "risk":
            await ready.wait()
        elif name == "map":
            await release.wait()
        else:
            assert ended == ["risk"] and running == {"map", "docs"}
            release.set()
        running.remove(name)
        ended.append(name)
        async for part in ok(messages, schemas):
            yield part

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    items = [ITEMS[0], dict(ITEMS[1], model="other"), ITEMS[2]]
    group = await asyncio.wait_for(app.send_group(parent, items, cfg, store=store), 8)
    gid = group["group_id"]
    assert started[-1] == "docs" and group["status"] == "succeeded" and group["delivered"]
    assert [i["item_id"] for i in group["items"]] == ["map", "risk", "docs"]
    store = reopen(cfg, store)
    assert [group] == await app.list_groups(parent, cfg, store=store)
    assert not await app.stop_group(store, parent, gid)
    assert not await app.deliver_group(parent, gid, cfg, store=store)
    state = store.load(parent)
    assert state.finished and state.step == 1 and state.tokens_in == state.tokens_out == 0
    assert len(store.history(parent)) == 2
    assert [m["tool_call_id"] for m in state.messages if m["role"] == "tool"] == [i["call_id"] for i in group["items"]]
    assert [r.splitlines()[-1] for r in results(state.messages)] == ["answer-map", "answer-risk", "answer-docs"]
    report = security_report(store, parent)
    assert report["tool"] == report["model"] == 3 and report["parallel"] == 0
    assert all(report["children"][i["child_session_id"]] == {"model": 1, "tool": 0} for i in group["items"])
    child = group["items"][0]["child_session_id"]
    monkeypatch.setattr(app.requests, "stream_chat", ok)
    follow = await app.send_child(parent, child, "continue", cfg, store=store, on_update=lambda _: None,
                                  choose_child_approval=unexpected_approval)
    assert follow.ok and follow.meta["delegation_turn"] == 2
    assert [group] == await app.list_groups(parent, cfg, store=store)
    assert "answer-map" in await manage(["group", "show", gid], store, parent, cfg, None)
    assert group_items(subagent_args("/subagents group start " + json.dumps(items))) == items


@pytest.mark.parametrize("bad", [dict(role="coding"), dict(role="test"), dict(role="missing"), dict(model="other2")])
async def test_whole_preflight(host, monkeypatch, bad):
    cfg, store, parent = host
    before = store.snapshot(parent)
    with pytest.raises(ValueError, match="risk"):
        await app.send_group(parent, [ITEMS[0], dict(ITEMS[1], **bad)], cfg, store=store)
    assert store.snapshot(parent) == before and store.list_sessions() == [parent]
    assert not security_report(store, parent)["tool"]


async def test_tool_policy_denial_precedes_any_dispatch(host, monkeypatch):
    cfg, store, parent = host
    requests = []

    async def policy(extensions, kind, **data):
        requests.append(data["arguments"]["task"])
        return data["arguments"]["task"] != "risk"

    monkeypatch.setattr("coding_agent.host.permissions.decide", policy)
    with pytest.raises(ValueError, match="risk"):
        await app.send_group(parent, ITEMS, cfg, store=store)
    assert requests == ["map", "risk"] and store.list_sessions() == [parent]
    assert security_report(store, parent)["tool"] == 0


async def test_stop_one_of_two_active_parents_and_keep_finished_evidence(host, monkeypatch):
    cfg, store, parent = host
    other = app.new_delegation_parent(cfg, store)
    both = asyncio.Event()
    release = asyncio.Event()
    count = 0

    async def stream(messages, schemas, **options):
        nonlocal count
        if user_task(messages) == "risk":
            count += 1
            if count == 2:
                both.set()
            await release.wait()
        async for part in ok(messages, schemas):
            yield part

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    turns = [asyncio.create_task(app.send_group(pid, ITEMS[:2], cfg, store=store)) for pid in (parent, other)]
    try:
        async with asyncio.timeout(8):
            await both.wait()
            while True:
                view, = await app.list_groups(parent, cfg, store=store)
                if view["items"][0]["status"] == "done":
                    break
                await asyncio.sleep(.01)
            assert await app.stop_group(store, parent, view["group_id"])
            first = await turns[0]
            assert first["status"] == "cancelled" and first["items"][0]["body"] == "answer-map"
            assert not turns[1].done() and security_report(store, other)["parallel"] == 1
            release.set()
            assert (await turns[1])["status"] == "succeeded"
            assert all(security_report(store, pid)["model"] == 2 for pid in (parent, other))
    finally:
        release.set()
        for turn in turns:
            turn.cancel()
        await asyncio.gather(*turns, return_exceptions=True)


@pytest.mark.parametrize("limit", ["max_model_requests", "max_tool_calls", "max_parallel_calls"])
async def test_only_one_slot_or_reservation(host, monkeypatch, limit):
    cfg, store, parent = host
    cfg = replace(cfg, **{limit: 1})
    requests = []

    async def stream(messages, schemas, **options):
        requests.append(user_task(messages))
        async for part in ok(messages, schemas):
            yield part

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    group = await app.send_group(parent, ITEMS, cfg, store=store)
    unlimited = limit == "max_parallel_calls"
    assert requests == (["map", "risk", "docs"] if unlimited else ["map"])
    assert group["status"] == ("succeeded" if unlimited else "partial")
    if not unlimited:
        assert group["items"][1]["stop_reason"] == "exhausted"
    usage = security_report(store, parent)
    assert usage["tool"] == usage["model"] == len(requests) and usage["parallel"] == 0


@pytest.mark.parametrize("mode", ["one", "child", "all", "revoke", "parent", "timeout", "failure"])
async def test_stop_scope_and_cleanup(host, monkeypatch, mode):
    cfg, store, parent = host
    other = app.new_delegation_parent(cfg, store)
    both = asyncio.Event()
    waiting, closed = set(), set()
    release = asyncio.Event()

    async def stream(messages, schemas, **options):
        name = user_task(messages)
        if name in ("map", "risk"):
            waiting.add(name)
            if len(waiting) == 2:
                both.set()
            try:
                if name == "map" and mode == "failure":
                    raise RuntimeError("offline")
                if mode != "timeout" or name == "map":
                    await release.wait()
            finally:
                closed.add(name)
        async for part in ok(messages, schemas):
            yield part

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if mode == "timeout":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", .55)
    turn = asyncio.create_task(app.send_group(parent, ITEMS, cfg, store=store))
    try:
        async with asyncio.timeout(8):
            await both.wait()
            view, = await app.list_groups(parent, cfg, store=store)
            gid = view["group_id"]
            child = view["items"][0]["child_session_id"]
            assert not await app.stop_group(store, other, gid)
            assert not await app.stop_group(SessionStore(cfg.session_dir), parent, gid)
            if mode in ("one", "child"):
                assert view["status"] == "running" and view["items"][2]["status"] == "queued"
                assert await app.stop_group(store, parent, gid, "docs")
                if mode == "child":
                    assert await subagent.stop_child(store, parent, child)
                else:
                    assert await app.stop_group(store, parent, gid, "map")
                assert closed == {"map"}
                release.set()
            elif mode == "all":
                assert await app.stop_group(store, parent, gid)
            elif mode == "parent":
                turn.cancel()
                await asyncio.sleep(0)
                turn.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await turn
            elif mode == "revoke":
                (Path.home() / ".coding-agent" / ("STOP-" + parent)).touch()
            elif mode == "failure":
                release.set()
            if mode != "parent":
                await turn
            group, = await app.list_groups(parent, cfg, store=reopen(cfg, store))
            assert group["delivered"] and closed == {"map", "risk"}
            if mode in ("one", "child", "timeout", "failure"):
                assert group["status"] == "partial" and group["items"][1]["body"] == "answer-risk"
                assert group["items"][0]["status"] == {"timeout": "timed_out", "failure": "failed"}.get(mode, "cancelled")
            else:
                assert group["status"] == "cancelled" and not any(i["body"] for i in group["items"])
                assert security_report(store, parent)["model"] == 2
            assert security_report(store, parent)["parallel"] == 0
            assert not await app.stop_group(store, parent, gid)
            if mode == "revoke":
                with pytest.raises(PermissionError):
                    await app.send_group(parent, ITEMS, cfg, store=store)
                second = await app.send_group(other, [dict(ITEMS[0], task="other")], cfg, store=store)
                assert second["status"] == "succeeded"
    finally:
        release.set()
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)
