"""跨会话安全边界。使用合成凭据、临时文件及本地执行后端。"""

import asyncio
from base64 import b64encode
from dataclasses import replace
import json
from pathlib import Path
from urllib.parse import quote

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.session.export import OutputFilter, escape
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.host.shell.bash_options import BashOptions
from coding_agent.host.builder import AgentBuilder


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return Config("sample/only+marker-777", "http://127.0.0.1:1", "test", workspace=str(tmp_path),
                  no_skills=True, use_summary=False, session_dir=str(tmp_path / "sessions"), security_audit=True)


def test_encoded_key_all_splits(config):
    for value in (config.api_key.encode(), quote(config.api_key, safe="").encode(), b64encode(config.api_key.encode())):
        for cut in range(len(value) + 1):
            mask = OutputFilter((config.api_key,))
            out = mask.feed(b"prefix " + value[:cut]) + mask.feed(value[cut:] + b" suffix") + mask.feed(b"", final=True)
            assert out == b"prefix [REDACTED] suffix"


async def test_full_log_and_updates(config):
    updates = []

    async def backend(*args, on_data, **kwargs):
        assert config.api_key not in repr(kwargs)
        await on_data(b"line\n" * 3000 + config.api_key[:10].encode())
        await asyncio.sleep(.15)
        await on_data(config.api_key[10:].encode() + b"\n")
        return {"exit_code": 0, "timed_out": False}

    tools = build_default_registry(config.workspace, config=config, bash_options=BashOptions(operations=backend))
    result = await tools.get("bash").execute(command="echo sample", on_update=updates.append)
    assert result.ok and updates and "[REDACTED]" in result.content
    log = Path(result.meta["full_output_path"]).read_bytes()
    assert log.endswith(b"[REDACTED]\n")
    assert config.api_key[:10] not in repr(updates) and config.api_key.encode() not in log


@pytest.mark.parametrize("storage", [SessionStore, MemorySessionStore])
async def test_concurrent_family_reservations_and_reopen(config, storage):
    store = storage(config.session_dir)
    parent = store.new_session("synthetic")
    child = store.new_session("synthetic", delegated_from=parent)
    cfg = replace(config, max_model_requests=2)
    attempts = [Security(store, sid, cfg).record("model", purpose, "dispatch")
                for sid, purpose in ((parent, "main"), (child, "summary"), (child, "main"))]
    results = await asyncio.gather(*attempts, return_exceptions=True)
    assert sum(isinstance(item, PermissionError) for item in results) == 1
    if storage is SessionStore:
        store = storage(config.session_dir)
        assert (store.root / f"{parent}.security.json").stat().st_mode & 0o077 == 0
    else:
        assert not store.root.exists()
    with pytest.raises(PermissionError, match="预算"):
        await Security(store, child, cfg).record("model", "branch_summary", "dispatch")
    assert security_report(store, child) == security_report(store, parent)
    assert security_report(store, child)["model"] == 2


async def test_actual_dispatch_limits_and_audit(config, monkeypatch):
    store = SessionStore(config.session_dir)
    requests = []
    config = replace(config, max_model_requests=2, max_tool_calls=1)
    (Path(config.workspace) / "data").write_text(config.api_key)

    async def stream(messages, schemas, **kwargs):
        requests.append(messages)
        assert config.api_key not in repr(messages)
        yield StreamEvent("tool_call", tool_call_id=f"read{len(requests)}", tool_name="read",
                          tool_args_raw='{"path":"data"}')
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("read twice", config, store=store)
    assert len(requests) == 2 and "[REDACTED]" in repr(requests[1])
    report = security_report(store, state.session_id)
    assert report["model"] == 2 and report["tool"] == 1
    assert [r["phase"] for r in report["events"] if r["kind"] == "tool"] == [
        "proposed", "dispatch", "success", "proposed", "exhausted"]
    assert report["events"][-1]["phase"] == "exhausted"
    assert config.api_key not in repr(state.messages) and "data" not in json.dumps(report)


async def test_revocation_unknown_and_denied(config):
    store = MemorySessionStore(config.session_dir)
    sid = store.new_session("synthetic")
    agent = await AgentBuilder.build(config)
    marker = Path.home() / ".coding-agent/STOP"
    marker.parent.mkdir(parents=True, exist_ok=True)
    calls = []

    async def backend(**kwargs):
        calls.append(True)
        raise OSError(config.api_key)

    async with agent.turn([]) as caps:
        with store.claim(sid):
            caps.scope.bind_session(Security(store, sid, caps.config))
            bound = caps.scope.bind(backend, "external-private")
            checked = await caps.scope.prepare(bound, {})
            marker.touch()
            assert not (await checked()).ok and not (await bound()).ok
            marker.unlink()
            with pytest.raises(OSError):
                await bound()
    events = security_report(store, sid)["events"]
    assert calls == [True]
    assert [e["phase"] for e in events] == [
        "proposed", "revoked", "proposed", "denied", "proposed", "dispatch", "unknown"]
    assert config.api_key not in repr(events) and "external-private" not in repr(events)


async def test_audit_write_failure_and_stop(config, monkeypatch, caplog):
    store = SessionStore(config.session_dir)
    sid = store.new_session("synthetic")
    outside = Path(config.workspace) / "original"
    outside.write_text("safe")
    (store.root / f"{sid}.security.json").symlink_to(outside)
    with pytest.raises(PermissionError, match="安全记录"):
        await Security(store, sid, config).record("model", "main", "dispatch")
    assert outside.read_text() == "safe" and "写入失败" in caplog.text
    marker = Path.home() / ".coding-agent/STOP"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    monkeypatch.setattr(app.requests, "stream_chat", lambda *a, **k: pytest.fail("unexpected request"))
    state = await app.run_task("hello", replace(config, security_audit=False), store=store)
    assert state.stop_reason != "done"


def test_html_and_bidi():
    assert escape("中文\n\u202e<script>\x1b") == "中文\n\\u202e&lt;script&gt;\\x1b"


async def test_attachment_confirmation_at_local_endpoint(config, tmp_path):
    """Use actual HTTP to count deliveries. The endpoint only acknowledges transport."""
    web = pytest.importorskip("aiohttp.web")
    from coding_agent.host.images import load_image
    from test_image_input import _png

    seen = []

    async def receive(request):
        seen.append((request.path, request.headers.get("Authorization"), await request.json()))
        delta = dict(index=0, delta=dict(content="ok"), finish_reason="stop")
        body = "data: " + json.dumps(dict(choices=[delta])) + "\n\ndata: [DONE]\n\n"
        return web.Response(text=body, content_type="text/event-stream")

    server = web.Application()
    server.router.add_post("/{name}/chat/completions", receive)
    runner = web.AppRunner(server)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        first = replace(config, base_url=url + "/one", image_models=(config.model,))
        second = replace(first, base_url=url + "/two", api_key="second-test-secret")
        image = load_image(_png(tmp_path))
        state = await app.run_task("synthetic-history", first, images=[image])
        assert state.finished and len(seen) == 1
        sid = state.session_id
        with pytest.raises(ValueError, match="端点"):
            await app.submit_turn(sid, "again", second)
        with pytest.raises(ValueError, match="confirm-history"):
            await app.switch_model(sid, second.model, second)
        assert len(seen) == 1
        await app.switch_model(sid, second.model, second, confirm_history=True)
        assert len(seen) == 1
        await app.submit_turn(sid, "again", second)
        assert [(path, auth) for path, auth, _ in seen] == [
            ("/one/chat/completions", "Bearer " + first.api_key),
            ("/two/chat/completions", "Bearer " + second.api_key)]
        assert all(image.data_b64 in str(body) and "synthetic-history" in str(body) for _, _, body in seen)
    finally:
        await runner.cleanup()


def test_only_user_settings_can_set_budgets(config, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name, value in (("AGENT_MODEL", config.model), ("AGENT_BASE_URL", config.base_url),
                        ("AGENT_API_KEY", config.api_key)):
        monkeypatch.setenv(name, value)
    user = Path.home() / ".coding-agent/settings.json"
    project = tmp_path / ".coding-agent/settings.json"
    for path, limit in ((user, 4), (project, 400)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"maxModelRequests": limit, "maxToolCalls": limit, "securityAudit": limit == 4}))
    cfg = Config.from_env(workspace=str(tmp_path), trust_project_resources=True)
    assert (cfg.max_model_requests, cfg.max_tool_calls, cfg.security_audit) == (4, 4, True)
    for invalid in ({"maxModelRequests": True}, {"maxToolCalls": 0}, {"securityAudit": "false"}):
        user.write_text(json.dumps(invalid))
        with pytest.raises(ValueError):
            Config.from_env(workspace=str(tmp_path))


async def test_exhaustion_keeps_approval_pending_and_queryable(config, tmp_path):
    from typer.testing import CliRunner
    from coding_agent.host.main import app as cli
    from test_approval import paused

    store = SessionStore(config.session_dir)
    sid = paused(store, tmp_path)
    cfg = replace(config, max_tool_calls=1)
    details = await app.approval_details(sid, cfg, store=store)
    await Security(store, sid, cfg).record("tool", "bash", "dispatch")
    with pytest.raises(PermissionError, match="预算"):
        await app.decide_approval(sid, details["token"], "approve", cfg, store=store)
    assert not (tmp_path / "approved.txt").exists()
    assert store.load(sid).stop_reason == "requires_approval"
    assert (await app.approval_details(sid, cfg, store=store))["token"] == details["token"]
    args = ["diagnose", sid, "--sessions-dir", cfg.session_dir, "--security"]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0
    report = json.loads(result.output)
    assert report["events"][-1]["phase"] == "exhausted" and report["tool"] == 1
    assert "approved.txt" not in result.output and details["token"] not in result.output
    report["events"][-1]["source"] = "untrusted-marker"
    (store.root / f"{sid}.security.json").write_text(json.dumps(report))
    refused = CliRunner().invoke(cli, args)
    assert refused.exit_code and "untrusted-marker" not in refused.output
