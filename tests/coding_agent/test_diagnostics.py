import asyncio
import shlex
from dataclasses import replace
from copy import deepcopy
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent, Usage
from coding_agent.host import runtime as app
from coding_agent.host.console import render
from coding_agent.host.main import app as cli_app
from coding_agent.host.console.render import render_diagnostics
from coding_agent.host.config import Config
from coding_agent.host.view import estimate_prompt_tokens
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.session.memory.store import MemorySessionStore


def request():
    return {"step": 1, "model": "saved-model", "input_estimate": 1234, "input_budget": 32000,
            "max_output_tokens": 4000, "max_steps": 6, "message_count": 2}


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
def test_recorded_request_and_legacy_unknown_are_distinct(tmp_path, store_type):
    store = store_type(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    assert store.diagnostics(sid)["request"] is None
    with store.claim(sid):
        store.record_request(sid, request())
        assert store._read(sid)[2]["request_info"] == request()
        state = store.load(sid)
        state.step = 1
        state.messages.append({"role": "assistant", "content": "private response"})
        state.finished, state.stop_reason = True, "done"
        state.tokens_in, state.tokens_out = 30, 8
        store.append_step(sid, state)
    info = store.diagnostics(sid)
    assert info["request"] == request()
    assert info["turn_steps"] == 1 and info["tokens_in"] == 30
    assert info["messages"] == {"user": 1, "assistant": 1, "tool": 0}
    assert not info["can_try_resume"]
    child = store.fork(sid)
    assert store.diagnostics(child)["request"] == request()
    edited = store.fork(sid, message=1)
    assert store.diagnostics(edited)["request"] is None
    path = store.export(sid, tmp_path / "request.jsonl")
    imported = store.import_session(path)
    assert store.diagnostics(imported)["request"] == request()


def test_diagnostics_accepts_legacy_null_tool_calls(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "done", "tool_calls": None})
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    assert store.diagnostics(sid)["tool_calls"] == 0


@pytest.mark.parametrize("updates", [{"api_key": "forbidden"}, {"step": True}, {"input_estimate": -1},
                                     {"input_budget": 0}, {"model": ""}, {"step": 2}])
def test_invalid_request_does_not_change_log(tmp_path, updates):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    with store.claim(sid), pytest.raises(ValueError):
        store.record_request(sid, {**request(), **updates})
    assert (store.root / f"{sid}.jsonl").read_bytes() == before


def test_pending_is_reported_separately_without_command_arguments(tmp_path, monkeypatch, capsys):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("secret-task", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "w", "type": "function", "function": {"name": "write", "arguments": '{"content":"do-not-display"}'}},
    ]})
    store.begin_tools(sid, state)
    info = store.diagnostics(sid)
    assert info["status"] == "interrupted_tools" and not info["can_try_resume"]
    assert info["step"] == 0 and info["pending"]["step"] == 1
    render_diagnostics(info)
    output = capsys.readouterr().out
    assert "禁止自动重放" in output and "do-not-display" not in output


def test_tool_error_positions_do_not_expand_private_output(tmp_path, capsys):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.extend([
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "r", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "r", "content": "工具执行失败：private-output"},
    ])
    state.stop_reason = "max_steps"
    store.append_step(sid, state)
    info = store.diagnostics(sid)
    assert info["tool_failure_markers"] == [{"node": 3, "tool_call_id": "r", "tool": "read"}]
    render_diagnostics(info)
    assert "private-output" not in capsys.readouterr().out


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "cancelled", "context_overflow", "max_steps"])
def test_stop_recommendation_never_bypasses_state(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    info = store.diagnostics(sid)
    assert info["can_try_resume"] == (reason in ("cancelled", "max_steps"))
    assert not info["can_recover_context"]
    assert store.load(sid) == state


@pytest.mark.parametrize("platform", ["nt", "posix"])
@pytest.mark.parametrize(("quotes", "escaped"), [
    ("'", "''"),
    ("\u2018", "\u2018\u2018"),
    ("\u2019", "\u2019\u2019"),
    ("\u201a", "\u201a\u201a"),
    ("\u201b", "\u201b\u201b"),
    ("'\u2018\u2019\u201a\u201b", "''\u2018\u2018\u2019\u2019\u201a\u201a\u201b\u201b"),
])
def test_recovery_hint_quotes_sessions_dir(tmp_path, monkeypatch, capsys, platform, quotes, escaped):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    info = {**store.diagnostics(sid), "status": "context_overflow", "can_recover_context": True}
    directory = tmp_path / f"custom folder {quotes}tag $archive"
    monkeypatch.setattr(render, "os", SimpleNamespace(name=platform))
    render_diagnostics(info, sessions_dir=directory)
    hint = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("li-agent resume"))
    prefix = f"li-agent resume {sid} --recover-context --sessions-dir "
    if platform == "nt":
        expected = tmp_path.as_posix() + f"/custom folder {escaped}tag $archive"
        assert hint == prefix + f"'{expected}'"
    else:
        assert shlex.split(hint) == [*prefix.split(), directory.as_posix()]


def test_diagnose_is_offline_redacts_secrets_and_distinguishes_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "local-private-token")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("private-task", workspace=tmp_path)
    store.set_name(sid, "name local-private-token sk-example-token")
    info = store.diagnostics(sid)
    render_diagnostics(info, config=Config(base_url="http://127.0.0.1:1", api_key="local-private-token", model="configured-model"))
    output = capsys.readouterr().out
    assert "unknown" in output and "configured-model" in output
    assert "local-private-token" not in output and "sk-example-token" not in output
    monkeypatch.delenv("AGENT_API_KEY")
    result = CliRunner().invoke(cli_app, ["diagnose", sid, "--sessions-dir", str(store.root)])
    assert result.exit_code == 0 and "unknown" in result.output
    assert "private-task" not in result.output


def test_show_redacts_legacy_body_and_summary_without_changing_storage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "local-private-token")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.append({"role": "assistant", "content": "local-private-token sk-example-token"})
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    result = CliRunner().invoke(cli_app, ["show", sid, "--sessions-dir", str(store.root)])
    assert result.exit_code == 0
    assert "local-private-token" not in result.output and "sk-example-token" not in result.output
    assert (store.root / f"{sid}.jsonl").read_bytes() == before


async def test_failed_diagnostic_write_prevents_model_request(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    requested = False

    def fail(*args):
        raise OSError("disk failed")

    async def forbidden_stream(*args, **kwargs):
        nonlocal requested
        requested = True
        if False:
            yield

    monkeypatch.setattr(store, "record_request", fail)
    monkeypatch.setattr(app.requests, "stream_chat", forbidden_stream)
    state = await app.run_task("task", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path)), store=store)
    assert state.stop_reason == "model_error:OSError" and not requested


async def test_main_budget_records_prefix_usage_and_reverts_after_missing_usage(tmp_path, monkeypatch):
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="first",
                    workspace=str(tmp_path), use_summary=False, no_skills=True, max_steps=3)
    store = SessionStore(tmp_path / "sessions")
    monkeypatch.setattr("coding_agent.host.prompt.Path.home", lambda: tmp_path / "empty-home")
    (tmp_path / "note.txt").write_text("synthetic text", encoding="utf-8")
    records, requests = [], []
    record_request = store.record_request

    def record(session_id, item):
        records.append(item)
        record_request(session_id, item)

    async def stream(messages, schemas, **kwargs):
        requests.append((deepcopy(messages), schemas))
        if len(requests) == 1:
            yield StreamEvent("usage", usage=Usage(500, 2, 300))
        if len(requests) <= 2:
            yield StreamEvent("tool_call", tool_call_id=f"read_{len(requests)}", tool_name="read",
                              tool_args_raw='{"path":"note.txt"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="OK")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(store, "record_request", record)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("read note", config, store=store)
    assert state.finished and state.tokens_in == 500
    next_config = replace(config, model="second", base_url="http://127.0.0.1:2")
    with pytest.raises(ValueError, match="端点"):
        await app.submit_turn(state.session_id, "continue", next_config, store=store)
    with pytest.raises(ValueError, match="confirm-history"):
        await app.switch_model(state.session_id, "second", next_config, store=store, confirm_history="false")
    assert len(requests) == 3
    await app.switch_model(state.session_id, "second", next_config, store=store, confirm_history=True)
    continued = await app.submit_turn(state.session_id, "continue", next_config, store=store)
    assert continued.finished and continued.tokens_in == 500
    estimates = [estimate_prompt_tokens(view, tools=tools) for view, tools in requests]
    assert [item["input_estimate"] for item in records] == [
        estimates[0], 500 + estimates[1] - estimates[0], estimates[2], estimates[3],
    ]
    timeline = store.diagnostics(state.session_id)["timeline"]
    assert [r["context_trace"]["sent_source"] for r in timeline] == ["local", "prefix_usage", "local", "local"]
    assert timeline[0]["usage"]["cache_read_tokens"] == 300
    assert timeline[1]["usage"] is None
    assert [item["model"] for item in records] == ["first"] * 3 + ["second"]


async def test_live_diagnostics_match_real_model_and_saved_context(api_config, tmp_path):
    config = replace(api_config, workspace=str(tmp_path), max_steps=5, use_summary=False)
    store = SessionStore(config.session_dir)
    (tmp_path / "note.txt").write_text("HEMLOCK-612", encoding="utf-8")
    async with asyncio.timeout(90):
        state = await app.run_task("Read note.txt using read, then reply with its code. Use no other tools.", config, store=store)
        assert state.finished
        info = store.diagnostics(state.session_id)
        assert info["request"]["model"] == config.model
        assert info["request"]["step"] == state.step
        assert 0 < info["request"]["input_estimate"] <= config.input_token_budget
        assert info["tool_calls"] >= 1 and info["messages"]["tool"] >= 1
        assert info["tokens_in"] == state.tokens_in and info["tokens_out"] == state.tokens_out
        assert not info["can_try_resume"]
        before = deepcopy(state)
        result = CliRunner().invoke(cli_app, ["diagnose", state.session_id, "--sessions-dir", str(store.root)])
        assert result.exit_code == 0 and config.model in result.output
        assert "HEMLOCK-612" not in result.output
        assert store.load(state.session_id) == before


async def test_redacted_replay_links_trim_check_and_unverified_edit(tmp_path, capsys):
    from coding_agent.plugins.context.budget.policy import CompactPolicy
    from coding_agent.plugins.context.summary.strategy import SummaryContext

    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    for name, args, content in (
        ("bash", '{"command":"uv run pytest hidden_payload.py","cwd":"' + "x" * 13000 + '"}', "工具执行失败：exit_code=1\n" + "hidden_payload" * 3000),
        ("write", "{}", "已创建 hidden_payload.py"),
    ):
        state.messages.extend([
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "reused", "type": "function", "function": {"name": name, "arguments": args}}]},
            {"role": "tool", "tool_call_id": "reused", "content": content},
        ])
    state.step = 2
    store.append_step(sid, state)
    manager = SummaryContext(CompactPolicy(12000), None)
    view = await manager(state.messages, [])
    trace = {**manager.trace, "sent_source": "local", "recovered": False}
    assert trace["before"] == 5 and trace["after"] == len(view) == 3
    assert trace["kept"] == [[1, 1], [3, 3]] and trace["removed"] == [[2, 2]]
    assert trace["summary"] == "local_overflow" and trace["summary_input"] > 12000
    item = {**request(), "step": 3, "message_count": 3, "input_budget": 12000, "context_trace": trace}
    for invalid in ({"text": "hidden_payload"}, {"summary": "hidden_payload"}, {"kept": [[True, 3]]}):
        with pytest.raises(ValueError):
            store.record_request(sid, {**item, "context_trace": {**trace, **invalid}})
    store.record_request(sid, item)
    store.record_metrics(sid, {"purpose": "main", "usage": None, "elapsed": 1, "model": "m", "outcome": "length"})
    state.step = 3
    state.stop_reason = "model_length"
    manager.flush(state)
    store.append_step(sid, state)
    path = store.export(sid, tmp_path / "redacted.jsonl", secrets=("hidden_payload",))
    assert "hidden_payload" not in path.read_text()
    imported = store.import_session(path)
    info = store.diagnostics(imported)
    assert store.diagnostics(imported)["timeline"] == info["timeline"]
    assert len(info["timeline"]) == 1 and info["timeline"][0]["context_trace"] == trace
    assert info["tool_evidence"]["last_check"] == {"node": 3, "kind": "pytest", "exit_code": 1, "approved": False}
    render_diagnostics(info)
    output = capsys.readouterr().out
    for expected in ("local_overflow", "node=5", "pytest", "exit_code=1", "model_length", "unknown"):
        assert expected in output
    assert "hidden_payload" not in output


def test_summary_and_main_measurements_stay_separate_on_replay(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    metric = {"purpose": "summary", "usage": None, "elapsed": 1, "model": "m", "outcome": "http_400"}
    store.record_metrics(sid, metric)
    store.record_request(sid, request())
    store.record_metrics(sid, {**metric, "purpose": "main", "outcome": "stop",
                               "usage": {"prompt_tokens": 10, "completion_tokens": 1,
                                         "cache_read_tokens": 0, "cache_write_tokens": None}})
    info = store.diagnostics(sid)
    assert [(r["purpose"], r["outcome"]) for r in info["timeline"]] == [("summary", "http_400"), ("main", "stop")]
    assert info["tokens_in"] == 0
    assert "10/1/0/unknown" in "\n".join(render._diagnostic_history(info))


@pytest.mark.parametrize("command", ["echo pytest", "pytest --help", "pytest || true", "pytest; echo done",
                                     "pytest --collect-only", "cat file | pytest", "python -c 'print(1)'"])
def test_non_check_or_ambiguous_command_is_unknown(command):
    import json
    from coding_agent.host.session.diagnostics import check_kind

    assert check_kind(json.dumps({"command": command})) is None


def test_recent_fallback_does_not_hide_original_summary_failure():
    trace = {"trigger": "input_budget", "source": "local", "estimate": 123, "sent_source": "local",
             "before": 4, "after": 3, "recovered": False, "kept": [[1, 1], [3, 3]], "removed": [[2, 2]],
             "summary_input": 90, "target": 2, "covered_before": 0, "covered_after": 0}
    rows = [{"purpose": "summary", "after_step": 1, "outcome": "http_400"}]
    for step in range(2, 12):
        rows.append({"purpose": "main", "step": step, "message_count": 3, "input_estimate": 88,
                     "context_trace": {**trace, "summary": "stream_error" if step == 2 else "already_attempted"}})
    output = "\n".join(render._diagnostic_history({"timeline": rows}))
    assert "http_400" in output and "stream_error" in output and "already_attempted" in output
    assert "step=5 " not in output
