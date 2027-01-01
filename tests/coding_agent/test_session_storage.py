"""两种会话后端的账本提交与持锁上下文。整个测试不调用模型。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host.session.session_scope import current_session


@pytest.fixture(params=[SessionStore, MemorySessionStore])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    backend = request.param(tmp_path / "sessions")
    yield backend
    if request.param is MemorySessionStore:
        assert not backend.root.exists()


@pytest.mark.parametrize("model", [None, "model"])
def test_new_session_checks_endpoint_before_publishing(store, model):
    with pytest.raises(ValueError, match="端点"):
        store.new_session("task", initial_model=model, endpoint_id="bad")
    assert store.list_sessions() == []
    assert not store.root.exists()


def test_failed_update_and_stale_references_leave_ledger_intact(store):
    sid = store.new_session("ledger")
    captured = []

    def reserve(ledger):
        captured.append(ledger)
        ledger["model"] += 1
        return ledger["model"]

    def fail(ledger):
        ledger["tool"] += 1
        ledger["events"].append({})
        raise RuntimeError("aborted")

    assert store.security_transaction(sid, reserve) == 1
    with pytest.raises(RuntimeError, match="aborted"):
        store.security_transaction(sid, fail)
    captured[0]["model"] = 99
    store.security_transaction(sid)["events"].append({})
    assert security_report(store, sid) == {"tool": 0, "model": 1, "events": []}
    with pytest.raises(ValueError):
        store.security_transaction("../invalid", reserve)
    assert len(captured) == 1


def test_stale_memory_offset_cannot_remove_a_complete_record(tmp_path):
    store = MemorySessionStore(tmp_path)
    sid = store.new_session("task")
    offset = store.snapshot(sid).valid_end
    store.set_name(sid, "retained")
    with pytest.raises(RuntimeError, match="日志已变化"):
        store._append_record(sid, offset, {"name": "stale"})
    assert store.snapshot(sid).header["name"] == "retained"


async def test_budget_uses_only_public_backend_operations(store, tmp_path):
    parent = store.new_session("parent")
    child = store.new_session("child", delegated_from=parent)
    # 不提供根目录、文件定位函数或内存实现细节。
    backend = SimpleNamespace(snapshot=store.snapshot, delegated_from=store.delegated_from,
                              security_transaction=store.security_transaction)
    cfg = Config("unused", "http://127.0.0.1:1", "test", workspace=str(tmp_path), max_model_requests=1)
    await Security(backend, child, cfg).record("model", "main", "dispatch")
    with pytest.raises(PermissionError, match="预算"):
        await Security(backend, parent, cfg).record("model", "summary", "dispatch")
    report = security_report(backend, child)
    assert report == security_report(backend, parent)
    assert report["model"] == 1
    assert [event["phase"] for event in report["events"]] == ["dispatch", "exhausted"]


async def test_nested_claim_restores_parent_but_revokes_inherited_child(store):
    parent = store.new_session("parent")
    child = store.new_session("child", delegated_from=parent)
    after_release = asyncio.Event()

    async def stale_task():
        await after_release.wait()
        with pytest.raises(PermissionError, match="未绑定会话"):
            current_session()

    with store.claim(parent):
        assert current_session()[1] == parent
        with store.claim(child):
            assert current_session()[1] == child
            task = asyncio.create_task(stale_task())
        assert current_session()[1] == parent
        after_release.set()
        await task
    with pytest.raises(PermissionError, match="未绑定会话"):
        current_session()
