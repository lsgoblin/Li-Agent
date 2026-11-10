"""CLI 会话命令与安全停止，不伪造模型响应。"""

from dataclasses import asdict

import pytest
from typer.testing import CliRunner

from agent_core.state import AgentState
from coding_agent.cli.main import app
from coding_agent.core.session import SessionStore


runner = CliRunner()


def environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")


def test_run_creates_session_and_local_commands_need_no_key(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "8001")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    result = runner.invoke(app, ["run", "task", "--workspace", str(tmp_path)])
    assert result.exit_code == 1, result.output
    store = SessionStore(tmp_path / "sessions")
    sid = store.list_sessions()[0]
    assert f"session_id={sid}" in result.output
    assert store.load(sid).stop_reason == "context_overflow"
    monkeypatch.delenv("AGENT_API_KEY")
    listing = runner.invoke(app, ["sessions"])
    assert listing.exit_code == 0 and sid in listing.output
    shown = runner.invoke(app, ["show", sid])
    assert shown.exit_code == 0 and "context_overflow" in shown.output


@pytest.mark.parametrize("stream_option", [[], ["--no-stream"]])
def test_resume_completed_session_is_offline_and_keeps_final_text(monkeypatch, tmp_path, stream_option):
    environment(monkeypatch, tmp_path)
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = AgentState(session_id=sid, step=1, finished=True, stop_reason="done",
                       messages=[{"role": "user", "content": "task"},
                                 {"role": "assistant", "content": "[red]DONE[/red] :smile:"}])
    store.append_step(sid, state)
    result = runner.invoke(app, ["resume", sid, "--max-steps", "3", *stream_option])
    assert result.exit_code == 0, result.output
    assert "[red]DONE[/red] :smile:" in result.output
    assert result.output.count("[red]DONE[/red] :smile:") == 1
    assert asdict(store.load(sid)) == asdict(state)


def test_resume_does_not_bypass_a_live_session_lock(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    with store.claim(sid):
        result = runner.invoke(app, ["resume", sid])
    assert result.exit_code == 2 and "另一个进程" in result.output


@pytest.mark.parametrize("sid", ["../escape", "0" * 32])
def test_show_reports_invalid_or_missing_session(monkeypatch, tmp_path, sid):
    environment(monkeypatch, tmp_path)
    result = runner.invoke(app, ["show", sid])
    assert result.exit_code == 2
    assert "Traceback" not in result.output


def test_cli_step_limit_is_validated_before_creating_session(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    result = runner.invoke(app, ["run", "task", "--max-steps", "0"])
    assert result.exit_code == 2
    assert SessionStore(tmp_path / "sessions").list_sessions() == []


def test_live_cli_run_pause_resume_and_show(api_config, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_USE_SUMMARY", "false")
    workspace = tmp_path / "repo"
    workspace.mkdir()
    target = workspace / "target.txt"
    target.write_text("version=1\n", encoding="utf-8")
    directory = tmp_path / "cli-sessions"
    task = (
        "FIRST use edit exactly once to replace version=1 with version=2 in target.txt. "
        "Do not read before editing. Make only ONE edit call in your first response. "
        "After the result, read target.txt to verify. Never repeat the successful edit. "
        "Finish after verification and include version=2 in your final answer."
    )
    first = runner.invoke(app, ["run", task, "--workspace", str(workspace),
                                "--max-steps", "1", "--sessions-dir", str(directory)])
    assert first.exit_code == 1, first.output
    assert target.read_text(encoding="utf-8") == "version=2\n"
    store = SessionStore(directory)
    sid = store.list_sessions()[0]
    assert f"session_id={sid}" in first.output
    resumed = runner.invoke(app, ["resume", sid, "--max-steps", "5", "--sessions-dir", str(directory)])
    assert resumed.exit_code == 0, resumed.output
    state = store.load(sid)
    assert state.finished and state.step > 1
    assert "version=2" in resumed.output
    assert sum(call["function"]["name"] == "edit" for message in state.messages
               for call in message.get("tool_calls", [])) == 1
    shown = runner.invoke(app, ["show", sid, "--sessions-dir", str(directory)])
    assert shown.exit_code == 0 and "stop_reason=done" in shown.output
