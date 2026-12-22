"""Permission inheritance, revocation and cancellation of child sessions."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent import app
from coding_agent.config import Config
from coding_agent.core.memory_session import MemorySessionStore
from coding_agent.core.security import Security, security_report
from coding_agent.harness.builder import AgentBuilder
from coding_agent.harness.delegation import capture
from coding_agent.plugin_runtime.permissions import permits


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


async def test_authenticated_audit_rejects_substitution_and_counter_changes(family):
    import json
    import os
    from coding_agent.core.session import SessionStore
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
