"""Permission inheritance, revocation and cancellation of child sessions."""

import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from test_delegation import configuration, results, tool, unexpected_approval, user_task

from agent_ai.types import StreamEvent

from coding_agent.host import runtime as app
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.storage import builtin_value
from coding_agent.host.delegation import capture
from coding_agent.host.permissions import permits


@pytest.fixture
def family(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = Config("test-secret", "http://127.0.0.1:1", "test", workspace=str(tmp_path),
                 max_active_seconds=20, max_tool_calls=10, security_audit=True)
    store = MemorySessionStore(tmp_path / "sessions")
    parent = store.new_session("parent")
    child = store.new_session("child", workspace=tmp_path, delegated_from=parent,
                              delegation_scope=capture(cfg, ["read", "write", "memory", "custom"]))
    return cfg, store, parent, child


async def test_no_expansion_after_reopen(family):
    cfg, store, parent, child = family
    higher = replace(cfg, permissions="full-access", max_tool_calls=100, max_active_seconds=None,
                     security_audit=False, discovery_tools=True)
    reopened = app.session_config(higher, store, child)
    assert reopened.effective_permissions == "default"
    assert reopened.max_active_seconds == 20 and reopened.max_tool_calls == 10 and reopened.security_audit
    agent = await AgentBuilder.build(reopened)
    async with agent.turn([], delegated=True) as caps:
        assert set(caps.registry.names()) == {"read", "write"}
    lower = app.session_config(replace(cfg, permissions="read-only", max_tool_calls=1), store, child)
    assert lower.max_tool_calls == 1 and not permits(lower, "write")
    legacy = store.new_session("old", workspace=cfg.workspace, delegated_from=parent)
    assert app.session_config(higher, store, legacy).effective_permissions == "read-only"


async def test_parent_revocation_stops_only_its_group(family):
    cfg, store, parent, child = family
    bound = app.session_config(cfg, store, child)
    marker = Path.home() / ".coding-agent" / ("STOP-" + parent)
    marker.parent.mkdir(parents=True)
    started = asyncio.Event()
    closed = asyncio.Event()

    async def operation():
        async with Security(store, child, bound).guard("model", "main"):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()

    task = asyncio.create_task(operation())
    await asyncio.wait_for(started.wait(), 2)
    marker.touch()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    assert closed.is_set() and not permits(bound, "read") and permits(cfg, "read")
    assert any(e["phase"] == "stop_cancelled" for e in security_report(store, child)["events"])
    other = store.new_session("unrelated")
    sibling = store.new_session("other", workspace=cfg.workspace, delegated_from=other)
    assert permits(app.session_config(cfg, store, sibling), "read")


@pytest.mark.skipif(os.name != "posix", reason="用 POSIX PID 验证进程树")
@pytest.mark.parametrize("storage", (MemorySessionStore, SessionStore))
async def test_revocation_during_two_active_delegations(tmp_path, monkeypatch, storage):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = replace(configuration(tmp_path), max_parallel_calls=1, max_tool_calls=2, security_audit=True)
    store = storage(cfg.session_dir)
    waiting, proceed = asyncio.Event(), asyncio.Event()
    requests = []
    pid_file = tmp_path / "running"

    async def stream(messages, schemas, **_):
        task = user_task(messages)
        requests.append(task)
        if results(messages):
            yield StreamEvent("text_delta", text="finished " + task)
            yield StreamEvent("done", finish_reason="stop")
            return
        if task in ("A", "B"):
            yield tool("delegate_task", task="child-" + task)
        elif task == "child-A":
            yield tool("bash", command='sleep 30 & echo "$$ $!" > running; wait; echo bad > late')
            yield tool("write", path="unexpected", content="bad")
        else:
            waiting.set()
            await proceed.wait()
            yield tool("write", path="ok", content="B")
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    turns = [asyncio.create_task(app.run_task(name, cfg, store=store, choose_child_approval=unexpected_approval))
             for name in ("A", "B")]
    try:
        async with asyncio.timeout(8):
            await waiting.wait()
            while not pid_file.exists() or not pid_file.stat().st_size:
                await asyncio.sleep(.01)
            pids = list(map(int, pid_file.read_text().split()))
            assert len(pids) == 2
            for pid in pids:
                os.kill(pid, 0)
            ids = {store.snapshot(sid).header["task"]: sid for sid in store.list_sessions()}
            for sid in ids.values():
                with pytest.raises(RuntimeError), store.claim(sid):
                    pytest.fail("活动会话锁提前释放")
            marker = Path.home() / ".coding-agent" / ("STOP-" + ids["A"])
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
            done, _ = await asyncio.wait(turns, timeout=4, return_when=asyncio.FIRST_COMPLETED)
            assert done == {turns[0]} and turns[0].cancelled()
            for pid in pids:
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
            assert security_report(store, ids["B"])["parallel"] == 1
            proceed.set()
            assert (await turns[1]).finished
        for name, sid in ids.items():
            with store.claim(sid):
                if name.endswith("A"):
                    with pytest.raises(UncertainSessionError):
                        store.load(sid)
                else:
                    assert store.load(sid).finished
        assert requests.count("A") == requests.count("child-A") == 1
        assert not (tmp_path / "late").exists() and not (tmp_path / "unexpected").exists()
        assert (tmp_path / "ok").read_text() == "B"
        for name, count in (("A", 2), ("B", 4)):
            report = security_report(store, ids[name])
            assert report == security_report(store, ids["child-" + name])
            assert (report["model"], report["tool"], report["parallel"]) == (count, 2, 0)
            assert {e["session"] for e in report["events"]} == {ids[name], ids["child-" + name]}
            assert any(e["phase"] == "stop_cancelled" for e in report["events"]) == (name == "A")
    finally:
        for turn in turns:
            turn.cancel()
        await asyncio.gather(*turns, return_exceptions=True)


@pytest.mark.parametrize("storage", (MemorySessionStore, SessionStore))
async def test_reopen_from_another_project_checks_outgoing_request(tmp_path, monkeypatch, storage):
    a, b = tmp_path / "A", tmp_path / "B"
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    (home / ".coding-agent").mkdir(parents=True)
    for root in (a, b):
        (root / ".git").mkdir(parents=True)
        (root / "local").write_text("project-" + root.name)
    (home / ".coding-agent/settings.json").write_text(json.dumps({"memoryProjects": {str(b): True}}))
    cfg = replace(configuration(b), permissions="full-access", trust_project_resources=True,
                  enabled_plugins=("builtin.memory", "builtin.filesystem"))
    agent = await AgentBuilder.build(cfg)
    builtin_value(cfg, "builtin.memory", "project", "notes", value=["private-B"])
    async with agent.turn([]) as caps:
        assert "private-B" in caps.prompt[0]
    store = storage(tmp_path / "sessions")
    parent = store.new_session("parent", workspace=a)
    child = store.new_session("child", workspace=a, delegated_from=parent,
                              delegation_scope=capture(configuration(a), ["read"]))
    if storage is SessionStore:
        store = storage(store.root)
    bound = app.session_config(cfg, store, child)
    assert bound.workspace == str(a) and not bound.trust_project_resources
    assert bound.effective_permissions == "default"
    seen = []

    async def stream(messages, schemas, **_):
        seen.append((str(messages), {s["function"]["name"] for s in schemas}))
        if not results(messages):
            yield tool("read", path="local")
            yield tool("write", path="bad", content="bad")
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.resume_task(child, cfg, store=store, choose_child_approval=unexpected_approval)
    assert state.finished and len(seen) == 2
    assert all(names == {"read"} and "private-B" not in text and "project-B" not in text for text, names in seen)
    assert "project-A" in seen[-1][0] and results(state.messages)[1].startswith("工具执行失败")
    assert not any((p / "bad").exists() for p in (a, b))


@pytest.mark.parametrize("mode", ["revoked", "timeout", "cancel"])
async def test_stop_while_waiting_rejects_late_approval(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    cfg = replace(configuration(tmp_path), security_audit=True)
    store = SessionStore(cfg.session_dir)
    waiting = asyncio.Event()
    approvals = []

    async def stream(messages, schemas, **_):
        if results(messages):
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")
            return
        if user_task(messages) == "root":
            yield tool("delegate_task", task="child")
        else:
            yield tool("bash", command="echo bad > late # rm")
        yield StreamEvent("done", finish_reason="tool_calls")

    async def choose(child, details):
        approvals.append((child, details["token"]))
        waiting.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return "approve"  # 面板在取消时递交了迟到的选择

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if mode == "timeout":
        monkeypatch.setattr(app, "DELEGATION_TIMEOUT", .8)
    turn = asyncio.create_task(app.run_task("root", cfg, store=store, choose_child_approval=choose))
    try:
        await asyncio.wait_for(waiting.wait(), 5)
        (child, token), = approvals
        parent = store.delegated_from(child)
        if mode == "revoked":
            marker = Path.home() / ".coding-agent" / ("STOP-" + parent)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        elif mode == "cancel":
            turn.cancel()
        done, _ = await asyncio.wait([turn], timeout=3)
        assert done and (turn.cancelled() or turn.result().finished)
        assert not (tmp_path / "late").exists()
        assert store.load(child).stop_reason == "cancelled"
        with pytest.raises(ValueError):
            await app.decide_approval(child, token, "approve", cfg, store=store)
        if mode == "cancel":
            async def next_command(*args, **kwargs):
                yield tool("bash", command="echo bad > next # rm")
                yield StreamEvent("done", finish_reason="tool_calls")

            monkeypatch.setattr(app.requests, "stream_chat", next_command)
            state = await app.resume_task(child, cfg, store=store)
            assert state.stop_reason == "requires_approval"
            details = await app.approval_details(child, cfg, store=store)
            assert details["token"] != token
            with pytest.raises(StaleApprovalError):
                await app.decide_approval(child, token, "approve", cfg, store=store)
            assert not (tmp_path / "next").exists()
            assert store.load(child).stop_reason == "requires_approval"
        assert not any(e["source"] == "approved_bash" for e in security_report(store, parent)["events"])
    finally:
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)


async def test_authenticated_audit_rejects_substitution_and_counter_changes(family):
    if os.name != "posix":
        pytest.skip("POSIX private audit key")
    cfg, _, _, _ = family
    store = SessionStore(Path(cfg.workspace) / "sessions")
    first, second = store.new_session("first"), store.new_session("second")
    key = Path.home() / ".coding-agent/audit.key"
    key.parent.mkdir(parents=True)
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    await Security(store, first, cfg).record("model", "main", "dispatch")
    assert security_report(store, first)["model"] == 1
    path = store.root / f"{first}.security.json"
    original = path.read_bytes()
    assert key.read_bytes() not in original
    (store.root / f"{second}.security.json").write_bytes(original)
    with pytest.raises(ValueError, match="认证"):
        security_report(store, second)
    tampered = json.loads(original)
    tampered["model"] = 0
    path.write_text(json.dumps(tampered))
    with pytest.raises(PermissionError, match="安全记录"):
        await Security(store, first, cfg).record("tool", "read", "dispatch")
    path.write_bytes(original)
    key.unlink()
    with pytest.raises(ValueError, match="认证"):
        security_report(store, first)
