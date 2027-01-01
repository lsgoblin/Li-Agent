"""在同一父会话内反复委派，按消息、工具结果和调用计数断言。"""

import asyncio
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest

from agent_ai.types import StreamEvent, Usage
from coding_agent.host import runtime as app
from coding_agent.plugins.entry.subagents import manage
from coding_agent.plugins.context.summary.strategy import SummaryResult
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.subagent.api import list_children, queue_steering
from tests.coding_agent.test_delegation import configuration, tool, unexpected_approval, user_task


@pytest.fixture(params=[MemorySessionStore, SessionStore])
async def chat(request, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = configuration(tmp_path)
    store = request.param(cfg.session_dir)
    seen = []

    async def stream(messages, schemas, **_):
        root = user_task(messages)
        prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        seen.append((root, prompt, str(messages)))
        yield StreamEvent("usage", usage=Usage(prompt_tokens=12, completion_tokens=3))
        if root == "parent" and messages[-1]["role"] == "user":
            if prompt in ("parent", "B"):
                yield tool("delegate_task", task="A" if prompt == "parent" else prompt)
            else:
                target, _, message = prompt.partition(" ")
                yield tool("delegate_task", task=message, child_session_id=target)
            yield StreamEvent("done", finish_reason="tool_calls")
        elif root == "A" and prompt in ("A", "private") and messages[-1]["role"] == "user":
            yield tool("write", path="first.txt" if prompt == "A" else "private.txt", content="original")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            if prompt == "adjust":
                queue_steering(store, parent, child, "adjusted")
            yield StreamEvent("text_delta", text="reply-" + prompt)
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    parent = state.session_id
    child, = set(store.list_sessions()) - {parent}
    return cfg, store, parent, child, seen


async def test_interleaved_children_retain_separate_history_and_usage(chat):
    cfg, store, parent, a, seen = chat
    first = store.load(a)
    opts = {"choose_child_approval": unexpected_approval}
    await app.submit_turn(parent, "B", cfg, store=store, **opts)
    b, = set(store.list_sessions()) - {parent, a}
    for target, text in ((a, "AA"), (b, "BB"), (a, "AAA")):
        if type(store) is SessionStore:
            store = SessionStore(store.root)
        result = await app.submit_turn(parent, target + " " + text, cfg, store=store, **opts)
        assert result.finished and "reply-" + text in result.messages[-2]["content"]
        assert seen[-2][0] == ("A" if target == a else "B")
        assert ("reply-B" if target == a else "reply-A") not in seen[-2][-1]
    assert set(store.list_sessions()) == {parent, a, b}
    current = store.load(a)
    assert current.messages[:len(first.messages)] == first.messages
    assert (current.step, current.tokens_in, current.tokens_out) == (first.step + 2, first.tokens_in + 24,
                                                                    first.tokens_out + 6)
    assert [t["turn"] for t in store.history(a)] == [1, 2, 3]
    for number in (1, 2, 3):
        item, = await list_children(store, parent, a, turn=number)
        assert item["turn"] == number and item["turn_count"] == 3
        assert item["body"] == "reply-" + "A" * number and item["delivered"]
        assert bool(item["changes"]) == (number == 1)
        assert item["reusable"] == (number == 3)
    old = await manage(["turn", a, "1"], store, parent, cfg, None)
    assert "第 1/3 轮" in old and "first.txt" in old and "reply-AAA" not in old
    assert "可续聊" in await manage([a], store, parent, cfg, None)
    with pytest.raises(ValueError):
        await list_children(store, parent, a, turn=4)


async def test_send_and_steer_without_parent_inference(chat):
    cfg, store, parent, child, seen = chat
    seen.clear()
    updates = []
    options = dict(store=store, choose_child_approval=unexpected_approval, on_update=updates.append)
    result = await app.send_child(parent, child, "adjust", cfg, **options)
    assert result.ok and "reply-adjusted" in result.content and updates
    assert [(root, msg) for root, msg, _ in seen] == [("A", "adjust"), ("A", "adjusted")]
    assert store.load(parent).finished and not store.pending(parent)
    assert "reply-adjusted" in store.load(parent).messages[-1]["content"]
    row, = await list_children(store, parent, child)
    assert row["turn"] == 2 and row["reusable"] and row["delivered"]
    assert not await app.deliver_child(parent, child, cfg, store=store)
    assert (await app.send_child(parent, child, "third", cfg, **options)).ok
    assert (await app.submit_turn(parent, child + " fourth", cfg, store=store,
                                  choose_child_approval=unexpected_approval)).finished
    row, = await list_children(store, parent, child)
    assert row["turn"] == 4 and row["body"] == "reply-fourth"


async def test_invalid_target_and_lock_never_fall_back_to_fresh_child(chat):
    cfg, store, parent, child, seen = chat
    other = store.new_session("other", workspace=cfg.workspace)
    before = store.load(child)
    seen.clear()
    with store.claim(child):
        for target in (child, other, "bad"):
            state = await app.submit_turn(parent, target + " check", cfg, store=store,
                                          choose_child_approval=unexpected_approval)
            assert "工具执行失败" in state.messages[-2]["content"]
    assert store.load(child) == before and set(store.list_sessions()) == {parent, child, other}
    assert all(root == "parent" for root, *_ in seen)
    with pytest.raises(ValueError):
        queue_steering(store, other, child, "wrong")


async def test_manual_send_checks_scope_model_and_parent(chat):
    cfg, store, parent, child, seen = chat
    before = store.load(child)
    original = store.load(parent)
    seen.clear()
    opts = dict(store=store, choose_child_approval=unexpected_approval, on_update=lambda _: None)
    with pytest.raises(ValueError):
        await app.send_child(child, child, "wrong", cfg, **opts)
    with pytest.raises((ValueError, PermissionError)):
        await app.send_child(parent, child, "wrong", replace(cfg, permissions="read-only"), **opts)
    with pytest.raises(PermissionError):
        await app.send_child(parent, child, "写入范围：项目内。只分析。", cfg, **opts)
    bad = replace(cfg, model="other", fallback_models=(cfg.model,))
    assert not (await app.send_child(parent, child, "wrong", bad, **opts)).ok
    assert not seen and store.load(parent) == original and store.load(child) == before


async def test_direct_followup_rejects_unrelated_manually_added_history(chat):
    cfg, store, parent, child, seen = chat
    await app.submit_turn(child, "private", cfg, store=store)
    row, = await list_children(store, parent, child)
    assert not row["reusable"] and "private" not in str(row)
    result = await app.send_child(parent, child, "query", cfg, store=store,
                                  choose_child_approval=unexpected_approval, on_update=lambda _: None)
    assert not result.ok
    assert "private" not in str(store.load(parent).messages)


async def test_evidence_frozen_before_manual_followup(chat, monkeypatch):
    cfg, store, parent, child, seen = chat
    original = app.run_delegation
    end = []

    async def race(**options):
        result = await original(**options)
        end.append(len(store.load(child).messages))
        assert (await app.submit_turn(child, "private", cfg, store=store)).finished
        return result

    monkeypatch.setattr(app, "run_delegation", race)
    await app.submit_turn(parent, child + " second", cfg, store=store, choose_child_approval=unexpected_approval)
    assert (Path(cfg.workspace) / "private.txt").exists()
    row, = await list_children(store, parent, child)
    assert row["body"] == "reply-second" and row["changes"] is None and not row["reusable"]
    assert row["evidence"] == f"{child}#{end[0]}"
    assert "private.txt" not in str(store.snapshot(parent))
    assert "reply-private" not in str(store.snapshot(parent))


async def test_reuse_after_compaction_keeps_full_history_and_counts(chat, monkeypatch):
    cfg, store, parent, child, seen = chat
    opts = dict(store=store, choose_child_approval=unexpected_approval)
    await app.submit_turn(parent, child + " before", cfg, **opts)
    before = store.load(child)

    async def summarize(*args, **kwargs):
        return SummaryResult(text="retained_summary", usage=Usage(prompt_tokens=7, completion_tokens=2))

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize)
    compacted = await app.compact_session(child, cfg, store=store)
    assert compacted.messages == before.messages and compacted.summary
    await app.submit_turn(parent, child + " after", cfg, **opts)
    assert "retained_summary" in seen[-2][-1]
    current = store.load(child)
    assert current.messages[:len(before.messages)] == before.messages
    assert (current.tokens_in, current.tokens_out) == (before.tokens_in + 7 + 12, before.tokens_out + 2 + 3)


@pytest.mark.parametrize("point", ["before", "recorded", "result"])
async def test_direct_command_is_atomic_and_recoverable(chat, monkeypatch, point):
    cfg, store, parent, child, seen = chat
    original = store.load(parent)
    append = store._append_record
    seen.clear()

    def interrupt(sid, end, record):
        if sid == parent and "direct_delegation" in record and point != "result":
            if point == "recorded":
                append(sid, end, record)
            raise OSError("command write interrupted")
        if sid == parent and "state" in record and point == "result":
            raise OSError("delivery interrupted")
        append(sid, end, record)

    monkeypatch.setattr(store, "_append_record", interrupt)
    opts = dict(choose_child_approval=unexpected_approval, on_update=lambda _: None)
    with pytest.raises((OSError, RuntimeError)):
        await app.send_child(parent, child, "direct", cfg, store=store, **opts)
    monkeypatch.setattr(store, "_append_record", append)
    if type(store) is SessionStore:
        store = SessionStore(store.root)
    if point == "before":
        assert store.load(parent) == original and not seen
        return
    with pytest.raises(UncertainSessionError):
        await app.resume_task(parent, cfg, store=store)
    row, = await list_children(store, parent, child)
    assert not row["delivered"] and not row["reusable"]
    if point == "recorded":
        assert not seen and row["status"] == "unknown"
        with pytest.raises(ValueError):
            await app.deliver_child(parent, child, cfg, store=store)
        return
    assert "可继续发送" in await manage(["deliver", child], store, parent, cfg, None)
    assert store.load(parent).finished
    assert not await app.deliver_child(parent, child, cfg, store=store)
    assert (await app.send_child(parent, child, "another", cfg, store=store, **opts)).ok
    assert [m for _, m, _ in seen] == ["direct", "another"]
    assert [t["turn"] for t in store.history(parent)] == [1, 2, 3]


async def test_stricter_redelivery_filter_survives_interruption_and_reopen(chat, monkeypatch):
    cfg, store, parent, child, seen = chat
    opts = dict(choose_child_approval=unexpected_approval, on_update=lambda _: None)
    seen.clear()

    def interrupt(sid, state, **kwargs):
        if sid == parent:
            raise OSError("delivery interrupted")
        append(sid, state, **kwargs)

    async def deny_result(extensions, kind, **data):
        return kind != "after_tool_call"

    append = store.append_step
    with monkeypatch.context() as patch:
        patch.setattr(store, "append_step", interrupt)
        with pytest.raises(OSError):
            await app.send_child(parent, child, "restricted", cfg, store=store, **opts)
        row, = await list_children(store, parent, child)
        assert row["body"] == "reply-restricted" and not row["delivered"]
        patch.setattr("coding_agent.plugin_runtime.hooks.decide", deny_result)
        with pytest.raises(OSError):
            await app.deliver_child(parent, child, cfg, store=store)
    if type(store) is SessionStore:
        store = SessionStore(store.root)
    row, = await list_children(store, parent, child)
    assert not row["delivered"] and row["body"] is None
    assert await app.deliver_child(parent, child, cfg, store=store)
    assert "策略隐藏" in store.load(parent).messages[-1]["content"]
    row, = await list_children(store, parent, child, turn=2)
    assert row["delivered"] and not row["reusable"] and row["body"] is None
    first, = await list_children(store, parent, child, turn=1)
    assert first["body"] == "reply-A"
    assert not (await app.send_child(parent, child, "again", cfg, store=store, **opts)).ok
    assert [m for _, m, _ in seen] == ["restricted"]


async def test_steer_rejected_while_saving_finished_turn(chat, monkeypatch):
    cfg, store, parent, child, seen = chat
    entered, release = Event(), Event()
    record = store.record_execution

    def pause(sid, data):
        if sid == child:
            entered.set()
            assert release.wait(5)
        record(sid, data)

    monkeypatch.setattr(store, "record_execution", pause)
    work = asyncio.create_task(app.send_child(parent, child, "done", cfg, store=store,
                                              choose_child_approval=unexpected_approval, on_update=lambda _: None))
    try:
        assert await asyncio.to_thread(entered.wait, 4)
        assert store.load(child).finished
        with pytest.raises(ValueError):
            queue_steering(store, parent, child, "late")
    finally:
        release.set()
        assert (await work).ok
    assert seen[-1][1] == "done"
