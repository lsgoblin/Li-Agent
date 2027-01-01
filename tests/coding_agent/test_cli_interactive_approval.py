"""用本地流和真实会话存储验证 CLI 审批，不访问模型端点。"""

import asyncio
import json

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as runtime
from coding_agent.cli import main as cli
from coding_agent.host.config import Config
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.host.session.store import SessionStore
from test_approval import paused
from test_session_cli import environment


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    environment(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "_interactive_approvals", lambda: True)
    requests = []

    async def stream(*args, **kwargs):
        requests.append(1)
        if len(requests) <= 2:
            number = len(requests)
            yield StreamEvent("tool_call", tool_call_id=f"ask-{number}", tool_name="bash",
                              tool_args_raw=json.dumps({"command": f"printf {number} >> actions.txt # rm"}))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="任务完成")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    return SessionStore(tmp_path / "sessions")


@pytest.mark.parametrize("entry", ["run", "temporary", "resume", "approval"])
def test_each_request_requires_fresh_choice(terminal, tmp_path, monkeypatch, entry):
    args = ["run", "task"]
    if entry == "temporary":
        args += ["--temporary", "--no-stream"]
    if entry in ("resume", "approval"):
        sid = paused(terminal, tmp_path)
        args = [entry, sid]
        if entry == "approval":
            details = asyncio.run(runtime.approval_details(sid, Config.from_env()))
            args += ["--decision", "reject", "--token", details["token"]]
    seen = []

    async def choose(body, status):
        assert str(tmp_path) in body and status(80)
        seen.append(body)
        if "approved.txt" in body:
            return "reject"
        if "printf 1" in body:
            assert not (tmp_path / "actions.txt").exists()
            return "approve"
        assert "printf 2" in body
        return "reject"

    monkeypatch.setattr(cli, "choose_approval", choose)
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, (result.exception, result.output)
    assert len(seen) == (3 if entry == "resume" else 2)
    assert (tmp_path / "actions.txt").read_text() == "1"
    assert not (tmp_path / "approved.txt").exists()
    if entry == "temporary":
        assert not list(terminal.root.glob("*.jsonl"))


@pytest.mark.parametrize("mode", ["eof", "interrupt", "pipe", "json", "stale"])
def test_pause_preserves_unexecuted_request(terminal, tmp_path, monkeypatch, mode):
    sid = paused(terminal, tmp_path)
    before = terminal.load(sid)
    seen = []

    async def choose(body, status):
        seen.append(body)
        if mode == "stale" and len(seen) == 1:
            return "approve"
        raise KeyboardInterrupt() if mode == "interrupt" else EOFError()

    async def stale(*args, **kwargs):
        raise StaleApprovalError("changed")

    monkeypatch.setattr(cli, "choose_approval", choose)
    monkeypatch.setattr(cli, "decide_approval", stale)
    if mode == "pipe":
        monkeypatch.setattr(cli, "_interactive_approvals", lambda: False)
    args = ["resume", sid] + (["--json"] if mode == "json" else [])
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == (2 if mode in ("pipe", "json") else 1), result.output
    assert len(seen) == {"pipe": 0, "json": 0, "stale": 2}.get(mode, 1)
    assert terminal.load(sid) == before
    assert not (tmp_path / "approved.txt").exists()


@pytest.mark.parametrize("mode", ["pipe", "json", "resume"])
def test_new_request_after_noninteractive_pause(terminal, tmp_path, monkeypatch, mode):
    runner = CliRunner()
    monkeypatch.setattr(cli, "_interactive_approvals", lambda: mode == "json")
    args = ["run", "task"] + (["--json"] if mode == "json" else [])
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 1, result.output
    if mode == "json":
        assert all(json.loads(line) for line in result.stdout.splitlines())
    sid = next(terminal.root.glob("*.jsonl")).stem
    assert terminal.load(sid).stop_reason == "requires_approval"
    assert not (tmp_path / "actions.txt").exists()
    if mode == "resume":
        monkeypatch.setattr(cli, "_interactive_approvals", lambda: True)
        seen = []

        async def reject(body, status):
            seen.append(body)
            return "reject"

        monkeypatch.setattr(cli, "choose_approval", reject)
        result = runner.invoke(cli.app, ["resume", sid])
        assert result.exit_code == 0, result.output
        assert len(seen) == 2 and "printf 1" in seen[0] and "printf 2" in seen[1]
        assert not (tmp_path / "actions.txt").exists()


@pytest.mark.parametrize("decision", [None, "cancel"])
def test_view_and_cancel_never_prompt(terminal, tmp_path, monkeypatch, decision):
    sid = paused(terminal, tmp_path)
    args = ["approval", sid]
    if decision:
        details = asyncio.run(runtime.approval_details(sid, Config.from_env()))
        args += ["--decision", decision, "--token", details["token"]]
    monkeypatch.setattr(cli, "choose_approval", lambda *_: pytest.fail("unexpected panel"))
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == (1 if decision else 0), result.output
    assert terminal.load(sid).stop_reason == "requires_approval"
    assert not (tmp_path / "approved.txt").exists()


@pytest.mark.parametrize("stdin,stdout,dumb", [(False, True, False), (True, False, False),
                                              (True, True, True), (True, True, False)])
def test_panel_requires_interactive_input_and_output(monkeypatch, stdin, stdout, dumb):
    from types import SimpleNamespace

    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: stdin),
                                                   stdout=SimpleNamespace(isatty=lambda: stdout)))
    monkeypatch.setattr(cli, "console", SimpleNamespace(is_terminal=True, is_dumb_terminal=dumb))
    assert cli._interactive_approvals() == (stdin and stdout and not dumb)
