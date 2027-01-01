"""仅使用合成配置、本地进程和故障注入验证宿主取消与累计预算。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host import security
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from test_approval import paused


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    return Config("test-secret", "http://127.0.0.1:1", "fixture", workspace=str(tmp_path),
                  no_skills=True, use_summary=False, session_dir=str(tmp_path / "sessions"),
                  max_parallel_calls=1, max_active_seconds=10)


@pytest.mark.parametrize("storage", (SessionStore, MemorySessionStore))
async def test_family_clock_parallel_and_idle(cfg, storage, monkeypatch):
    store = storage(cfg.session_dir)
    parent = store.new_session("root")
    child = store.new_session("child", delegated_from=parent)
    clock = 100
    monkeypatch.setattr(security, "time_ns", lambda: clock * 1_000_000_000)
    root = Security(store, parent, cfg)
    nested = Security(store, child, cfg)
    async with root.guard("tool", "delegate_task"):
        clock += 1
        async with nested.guard("model", "main"):
            clock += 2
            with pytest.raises(PermissionError, match="并发上限"):
                async with root.guard("tool", "read"):
                    pytest.fail("overlap started")
    report = security_report(store, parent)
    assert report["parallel"] == 0 and report["active_ns"] == 3_000_000_000
    assert report["model"] == report["tool"] == 1
    assert report["events"][-1]["phase"] == "parallel_limit"
    clock += 900
    if storage is SessionStore:
        store = storage(cfg.session_dir)
    async with Security(store, child, cfg).guard("model", "summary"):
        clock += 7
    with pytest.raises(PermissionError, match="累计运行时间"):
        async with Security(store, parent, cfg).guard("model", "main"):
            pytest.fail("over-budget request")
    report = security_report(store, parent)
    assert report["active_ns"] == 10_000_000_000 and report["parallel"] == 0
    assert report["events"][-1]["phase"] == "time_exhausted"


async def test_deadline_cancels_and_releases(cfg):
    cfg = replace(cfg, max_active_seconds=1)
    store = SessionStore(cfg.session_dir)
    sid = store.new_session("deadline")

    async def run():
        async with Security(store, sid, cfg).guard("tool", "read"):
            await asyncio.sleep(30)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run(), timeout=4)
    state = security_report(store, sid)
    assert state["parallel"] == 0 and state["active_ns"] >= 1_000_000_000
    assert state["events"][-1]["phase"] == "time_cancelled"


@pytest.mark.parametrize("audit", [False, True])
async def test_stop_cancels_stream_even_without_audit(cfg, monkeypatch, audit):
    cfg = replace(cfg, max_active_seconds=None, max_parallel_calls=None, security_audit=audit)
    store = MemorySessionStore(cfg.session_dir)
    ready, closed = asyncio.Event(), asyncio.Event()

    async def hanging(*args, **kwargs):
        try:
            ready.set()
            await asyncio.sleep(30)
            yield None
        finally:
            closed.set()

    monkeypatch.setattr(app.requests, "stream_chat", hanging)
    work = asyncio.create_task(app.run_task("test", cfg, store=store))
    await asyncio.wait_for(ready.wait(), timeout=3)
    (Path.home() / ".coding-agent/STOP").touch()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(work, timeout=3)
    assert closed.is_set()
    [sid] = store.list_sessions()
    phases = [evt["phase"] for evt in security_report(store, sid)["events"]]
    assert phases == (["dispatch", "unknown", "stop_cancelled"] if audit else [])


async def test_stop_approved_process_no_late_effect(cfg, tmp_path):
    store = SessionStore(cfg.session_dir)
    sid = paused(store, tmp_path, command="touch started; sleep 1; touch late # rm")
    token = (await app.approval_details(sid, cfg, store=store))["token"]
    work = asyncio.create_task(app.decide_approval(sid, token, "approve", cfg, store=store))
    async with asyncio.timeout(4):
        while not (tmp_path / "started").exists():
            if work.done():
                await work
                pytest.fail("did not start")
            await asyncio.sleep(.02)
    (Path.home() / ".coding-agent/STOP").touch()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(work, timeout=3)
    await asyncio.sleep(1)
    assert not (tmp_path / "late").exists()
    with pytest.raises(UncertainSessionError):
        store.load(sid)
    state = security_report(store, sid)
    assert state["parallel"] == 0
    assert [evt["phase"] for evt in state["events"]] == ["dispatch", "stop_cancelled", "unknown"]


def test_user_controls_only(cfg, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name, value in (("AGENT_MODEL", cfg.model), ("AGENT_API_KEY", cfg.api_key), ("AGENT_BASE_URL", cfg.base_url)):
        monkeypatch.setenv(name, value)
    user = Path.home() / ".coding-agent/settings.json"
    project = tmp_path / ".coding-agent/settings.json"
    project.parent.mkdir()
    for path, limit in ((user, 2), (project, 99)):
        path.write_text(json.dumps({"maxParallelCalls": limit, "maxActiveSeconds": limit}))
    active = Config.from_env(workspace=str(tmp_path), trust_project_resources=True)
    assert active.max_active_seconds == active.max_parallel_calls == 2
    for bad in ({"maxParallelCalls": True}, {"maxActiveSeconds": -1}):
        user.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            Config.from_env(workspace=str(tmp_path))
