"""CLI 会话命令与安全停止，不伪造模型响应。"""

import asyncio
import re
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent, Usage
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as runtime
from coding_agent.cli import main as cli
from coding_agent.cli.main import app
from coding_agent.host.config import Config
from coding_agent.plugins.context.summary.strategy import SummaryResult
from coding_agent.host.session.store import SessionStore
from test_approval import paused
from test_manual_compact import session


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


@pytest.mark.parametrize("full_screen", [False, True])
@pytest.mark.parametrize("limit", [None, 3])
def test_chat_cli_limits_steps_only_when_requested(monkeypatch, tmp_path, full_screen, limit):
    environment(monkeypatch, tmp_path)
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    seen = []

    async def chat(config, *, configure_workspace, **options):
        seen.append((config.max_steps, configure_workspace(str(tmp_path)).max_steps, options["full_screen"]))

    monkeypatch.setattr(cli, "chat", chat)
    options = ["--full-screen"] if full_screen else []
    if limit is not None:
        options.extend(["--max-steps", str(limit)])
    result = runner.invoke(app, ["chat", *options])
    assert result.exit_code == 0, result.output
    assert seen == [(limit, limit, full_screen)]


@pytest.mark.parametrize(("limit", "step"), [(None, 201), (2, 2), (200, 200)])
def test_step_limit_counts_past_200_and_resumes_saved_tool_results(monkeypatch, tmp_path, limit, step):
    environment(monkeypatch, tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("AGENT_USE_SUMMARY", "false")
    monkeypatch.setenv("AGENT_FALLBACK_MODELS", "alternate")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "40000")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    (tmp_path / "progress.txt").touch()
    requests = []

    async def stream(messages, schemas, *, model, **kwargs):
        requests.append((model, messages[-1]))
        number = len(requests)
        yield StreamEvent("usage", usage=Usage(3, 1))
        if number == 201:
            yield StreamEvent("text_delta", text="finished")
            yield StreamEvent("done", finish_reason="stop")
        else:
            yield StreamEvent("tool_call", tool_call_id=f"write-{number}", tool_name="write",
                              tool_args_raw=f'{{"path":"progress.txt","content":"{number}"}}')
            yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    options = [] if limit is None else ["--max-steps", str(limit)]
    result = runner.invoke(app, ["run", "task", "--workspace", str(tmp_path), "--no-skills", "--no-stream", *options])
    assert result.exit_code == (0 if limit is None else 1), result.output
    store = SessionStore(tmp_path / "sessions")
    [sid] = store.list_sessions()
    saved = store.load(sid)
    reason = "done" if limit is None else "max_steps"
    assert (saved.step, saved.stop_reason, len(requests)) == (step, reason, step)
    assert (saved.tokens_in, saved.tokens_out) == (step * 3, step)
    assert store.last_request(sid)["max_steps"] == limit

    if limit == 200:
        assert (tmp_path / "progress.txt").read_text() == "200"
        # 旧日志中的整数上限和已选模型不会为新的续跑设置上限。
        with store.claim(sid):
            store.select_model(sid, "alternate")
        monkeypatch.setattr(ToolRegistry, "get", lambda *_: pytest.fail("saved tool was replayed"))
        resume = ["resume", sid, "--no-skills", "--no-stream"]
        capped = runner.invoke(app, [*resume, "--max-steps", "200"])
        assert capped.exit_code == 1 and "max_steps" in capped.output
        assert store.load(sid) == saved and len(requests) == 200
        result = runner.invoke(app, resume)
        assert result.exit_code == 0, result.output
        final = store.load(sid)
        assert (final.step, final.turn_start_step, final.stop_reason) == (201, saved.turn_start_step, "done")
        assert (final.tokens_in, final.tokens_out) == (603, 201)
        assert final.messages[:-1] == saved.messages
        assert len(requests) == 201 and requests[-1] == ("alternate", saved.messages[-1])
        assert store.last_request(sid)["max_steps"] is None

    diagnosis = runner.invoke(app, ["diagnose", sid])
    assert diagnosis.exit_code == 0, diagnosis.output
    if limit != 2:
        assert "steps=201 turn_steps=201" in diagnosis.output and "max_steps=unlimited" in diagnosis.output
    else:
        assert "steps=2 turn_steps=2" in diagnosis.output and "max_steps=2" in diagnosis.output


@pytest.mark.parametrize(("decision", "reason", "code"), [
    ("approve", "done", 0),
    ("reject", "done", 0),
    ("reject", "no_progress", 1),
    ("cancel", "requires_approval", 1),
    ("approve", "requires_approval", 2),
])
@pytest.mark.parametrize("max_steps", [6, None])
def test_approval_decision_exit(monkeypatch, tmp_path, decision, reason, code, max_steps):
    environment(monkeypatch, tmp_path)
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, max_steps=max_steps)
    before = store.load(sid)
    details = asyncio.run(runtime.approval_details(sid, Config.from_env()))
    settings = tmp_path / ".coding-agent/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"runtime":{"maxSteps":false}}', encoding="utf-8")
    token = "wrong" if code == 2 else details["token"]
    continued = []

    async def continue_locally(task, config, store, initial, **kwargs):
        assert config.max_steps is None
        if decision == "reject":
            assert "用户拒绝" in initial.messages[-1]["content"]
        continued.append(initial)
        return replace(initial, stop_reason=reason, finished=reason == "done")

    monkeypatch.setattr(runtime, "_execute", continue_locally)
    result = runner.invoke(app, ["approval", sid, "--decision", decision, "--token", token, "--trust-project"])
    target = tmp_path / "approved.txt"
    if decision == "approve" and code == 0:
        assert target.read_text(encoding="utf-8") == "approved"
    else:
        assert not target.exists()
    assert len(continued) == (decision != "cancel" and code != 2)
    if decision == "cancel" or code == 2:
        assert store.load(sid) == before
    assert result.exit_code == code, result.output
    if code == 2:
        assert "标识" in result.output
    else:
        assert f"session_id={sid}" in result.stdout
        assert f"stop_reason={reason}" in result.stdout
        if code == 1:
            assert ("审批已取消" if decision == "cancel" else "审批后任务未完成") in result.stderr


@pytest.mark.parametrize("command", ["fork", "compact"])
@pytest.mark.parametrize("error", ["", "empty_summary"])
def test_summary_command_exit(monkeypatch, tmp_path, command, error):
    environment(monkeypatch, tmp_path)
    key = "text" if command == "fork" else "fake-provider-credential"
    monkeypatch.setenv("AGENT_API_KEY", key)
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    before = store.load(sid)

    async def summarize_locally(*args, **kwargs):
        if error:
            return SummaryResult(error=f"{error} {key} sk-fake-summary-key")
        return SummaryResult(text="本地摘要")

    if command == "fork":
        monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize_locally)
        result = runner.invoke(app, ["fork", sid, "--turn", "1", "--summary"])
        [child] = [item for item in store.list_sessions() if item != sid]
        assert result.stdout.split()[:2] == [f"session_id={child}", f"parent_session_id={sid}"]
        assert store.load(sid) == before
        saved = store.branch_info(child)["result"]
        assert bool(saved["error"]) == bool(error)
        assert saved["text"] == ("" if error else "本地摘要")
        expected = "分支摘要未完成：" if error else "本地摘要"
    else:
        monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize_locally)
        result = runner.invoke(app, ["compact", sid])
        saved = store.load(sid)
        assert saved.messages == before.messages
        assert saved.summary == (before.summary if error else "本地摘要")
        expected = "压缩未完成：" if error else "压缩已保存"
    assert result.exit_code == (1 if error else 0), result.output
    assert expected in result.stdout
    if error:
        assert error in result.stdout
    assert key not in result.output and "sk-fake-summary-key" not in result.output


def test_view_and_cancel_approval_ignore_model_and_runtime_settings(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    monkeypatch.delenv("AGENT_API_KEY")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "invalid")
    settings = tmp_path / ".coding-agent/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"runtime":null}', encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    before = store.load(sid)
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **kw: pytest.fail("offline approval must not request a model"))

    viewed = runner.invoke(app, ["approval", sid])
    assert viewed.exit_code == 0, viewed.output
    token = re.search(r"approval_token=([0-9a-f]+)", viewed.output).group(1)
    with store.claim(sid):
        locked = runner.invoke(app, ["approval", sid, "--decision", "cancel", "--token", token])
    assert locked.exit_code == 2 and "另一个进程" in locked.output
    invalid = runner.invoke(app, ["approval", sid, "--decision", "cancel", "--token", "wrong"])
    assert invalid.exit_code == 2 and "标识" in invalid.output
    cancelled = runner.invoke(app, ["approval", sid, "--decision", "cancel", "--token", token])
    assert cancelled.exit_code == 1 and "审批已取消" in cancelled.output
    assert store.load(sid) == before and not (tmp_path / "approved.txt").exists()


@pytest.mark.parametrize("args", [
    ["fork", "--summary"],
    ["compact"],
])
def test_session_commands_report_config_error_without_key(monkeypatch, tmp_path, args):
    environment(monkeypatch, tmp_path)
    key = "fake-provider-credential"
    monkeypatch.setenv("AGENT_API_KEY", f"  {key}  ")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", f"{key} sk-fake-config-key")
    result = runner.invoke(app, [args[0], "0" * 32, *args[1:]])
    assert result.exit_code == 2
    assert "进程环境 [AGENT_MAX_OUTPUT_TOKENS]" in result.output
    assert key not in result.output and "sk-fake-config-key" not in result.output
    assert "session_id=" not in result.stdout


def test_compact_request_over_budget_preserves_saved_session(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    monkeypatch.setattr("coding_agent.host.prompt.Path.home", lambda: tmp_path / "home")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "9000")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    log = store.root / f"{sid}.jsonl"
    before = log.read_bytes()

    def no_model(*args, **kwargs):
        pytest.fail("摘要超过输入预算时不应调用模型")

    monkeypatch.setattr(runtime.requests, "stream_chat", no_model)
    result = runner.invoke(app, ["compact", sid])
    assert log.read_bytes().startswith(before)
    saved = store.load(sid)
    assert saved.summary_stage == "local_overflow" and not saved.summary_until
    assert saved.summary_pending_until == 3 and saved.summary_missing_usage == 0
    assert "摘要请求超过输入预算" in result.stdout
    assert result.exit_code == 1


def test_compact_save_failure_returns_error(monkeypatch, tmp_path):
    environment(monkeypatch, tmp_path)
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)

    async def summarize_locally(*args, **kwargs):
        return SummaryResult(text="本地摘要")

    def fail(*args, **kwargs):
        raise OSError("摘要保存失败")

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", summarize_locally)
    monkeypatch.setattr(SessionStore, "append_step", fail)
    result = runner.invoke(app, ["compact", sid])
    assert result.exit_code == 2 and "摘要保存失败" in result.stdout


@pytest.mark.parametrize(("args", "reason"), [
    (["approval", "--decision", "cancel"], "同时提供 --token"),
    (["fork", "--summary", "--turn", "0"], "--turn"),
    (["compact", "--focus", "x" * 4001], "最多 4000 个字符"),
], ids=["approval-token", "fork-turn", "compact-focus"])
def test_session_commands_reject_invalid_arguments(monkeypatch, tmp_path, args, reason):
    environment(monkeypatch, tmp_path)
    result = runner.invoke(app, [args[0], "0" * 32, *args[1:]])
    assert result.exit_code == 2 and reason in result.output
    assert "session_id=" not in result.stdout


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
    info = store.diagnostics(sid)
    assert len(info["timeline"]) == len(info["request_metrics"])
    assert sum(row["usage"]["prompt_tokens"] for row in info["timeline"] if row.get("usage")) == state.tokens_in
    assert sum(row["usage"]["completion_tokens"] for row in info["timeline"] if row.get("usage")) == state.tokens_out
    assert "version=2" in resumed.output
    assert sum(call["function"]["name"] == "edit" for message in state.messages
               for call in message.get("tool_calls", [])) == 1
    shown = runner.invoke(app, ["show", sid, "--sessions-dir", str(directory)])
    assert shown.exit_code == 0 and "stop_reason=done" in shown.output
