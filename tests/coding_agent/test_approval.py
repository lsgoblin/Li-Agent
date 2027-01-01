import asyncio
from dataclasses import replace
import json

import pytest

from coding_agent.host import approvals, runtime as app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.plugins.shell.bash import BASH, execute
from coding_agent.host.shell.local_bash import resolve_bash
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext


def paused(store, workspace, command="printf approved > approved.txt # rm", *, marked=True, max_steps=6):
    sid = store.new_session("执行明确请求", workspace=workspace)
    store.record_request(sid, {"step": 1, "model": "test", "input_estimate": 100,
                              "input_budget": 32000, "max_output_tokens": 4000, "max_steps": max_steps, "message_count": 1})
    state = store.load(sid)
    state.step = 1
    state.tokens_in, state.tokens_out = 10, 3
    state.messages.extend([
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call-1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command})}},
            {"id": "skipped-2", "type": "function", "function": {"name": "write", "arguments": '{"path":"should-not-exist","content":"skipped"}'}},
        ]},
        {"role": "tool", "tool_call_id": "call-1", "content": "工具执行失败：该命令需要人工审批，尚未执行。",
         **({"approval_required": True} if marked else {})},
        {"role": "tool", "tool_call_id": "skipped-2", "content": "工具执行失败：调用未执行：运行已停止（requires_approval）。"},
    ])
    state.stop_reason = "requires_approval"
    store.append_step(sid, state)
    return sid


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
async def test_explicit_approval_executes_one_bound_command_and_keeps_budget(tmp_path, monkeypatch, store_type):
    store = store_type(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path),
                    max_steps=8)
    details = await app.approval_details(sid, config, store=store)
    assert not (tmp_path / "approved.txt").exists()

    async def inspect(task, actual_config, actual_store, initial, **kwargs):
        assert actual_config.max_steps == 8
        assert (tmp_path / "approved.txt").read_text() == "approved"
        assert not (tmp_path / "should-not-exist").exists()
        assert initial.step == 1 and initial.turn_start_step == 0
        assert initial.tokens_in == 10 and initial.tokens_out == 3
        assert initial.messages[-1]["role"] == "tool" and "exit_code=0" in initial.messages[-1]["content"]
        return initial

    monkeypatch.setattr(app, "_execute", inspect)
    state = await app.decide_approval(sid, details["token"], "approve", config, store=store)
    assert not store.pending(sid)
    assert store.load(sid) == state
    with pytest.raises(ValueError):
        await app.decide_approval(sid, details["token"], "approve", config, store=store)
    view = await SummaryContext(CompactPolicy(32000), None, enabled=False)(state.messages, [])
    assert not any("approval_required" in m for m in view)
    # 历史完成后分叉、导入仍能校验原审批绑定，不能把它当作新的批准。
    state.messages.append({"role": "assistant", "content": "done"})
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    child = store.fork(sid)
    assert store.load(child).finished
    imported = store.import_session(store.export(sid, tmp_path / "approved.jsonl"))
    assert store.load(imported).finished
    evidence = store.diagnostics(imported)["tool_evidence"]
    assert evidence["proposed"] == 2
    assert evidence["approval_required"] == evidence["approved_results"] == 1
    assert evidence["last_bash"]["approved"] and evidence["last_bash"]["exit_code"] == 0
    assert evidence["last_check"] is None


@pytest.mark.parametrize("choice", ["reject", "cancel"])
async def test_reject_and_cancel_never_start_command(tmp_path, monkeypatch, choice):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    before = store.load(sid)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    details = await app.approval_details(sid, config, store=store)

    async def inspect(task, config, store, initial, **kwargs):
        assert "用户拒绝" in initial.messages[-1]["content"]
        assert initial.step == before.step and initial.turn_start_step == before.turn_start_step
        return initial

    monkeypatch.setattr(app, "_execute", inspect)
    state = await app.decide_approval(sid, details["token"], choice, config, store=store)
    assert not (tmp_path / "approved.txt").exists()
    if choice == "cancel":
        assert state == before
        assert (await app.approval_details(sid, config, store=store))["token"] == details["token"]


async def test_wrong_or_changed_token_preserves_pause(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    details = await app.approval_details(sid, config, store=store)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    with pytest.raises(ValueError):
        await app.decide_approval(sid, "wrong", "approve", config, store=store)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before
    with store.claim(sid), pytest.raises(ValueError):
        store.choose_approval(sid, details["token"], str(tmp_path / "different-bash.exe"), "approve")
    with pytest.raises(ValueError):
        await app.resume_task(sid, config, store=store)


@pytest.mark.parametrize("command,marked", [("rm -rf /", True), ("echo safe # rm", False)])
async def test_deny_and_legacy_unmarked_requests_cannot_be_approved(tmp_path, command, marked):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, command, marked=marked)
    with pytest.raises(ValueError):
        await app.approval_details(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert "approved_command" not in BASH.parameters["properties"]
    result = await execute("echo safe # rm", workspace_root=str(tmp_path), approved_command=("different", str(tmp_path)))
    assert result.meta.get("requires_approval")


async def test_cancel_running_approved_process_remains_uncertain(tmp_path, monkeypatch):
    import os
    import sys
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable), prepend=os.pathsep)
    (tmp_path / "job.py").write_text("from pathlib import Path\nimport time\nPath('started').touch()\ntime.sleep(10)\nPath('late').touch()\n", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, "python job.py # rm")
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    details = await app.approval_details(sid, config, store=store)
    task = asyncio.create_task(app.decide_approval(sid, details["token"], "approve", config, store=store))
    async with asyncio.timeout(8):
        while not (tmp_path / "started").exists():
            await asyncio.sleep(.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"
    with pytest.raises(UncertainSessionError):
        await app.decide_approval(sid, details["token"], "approve", config, store=store)
    assert not (tmp_path / "late").exists()


async def test_failed_approval_journal_prevents_execution(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    token = (await app.approval_details(sid, config, store=store))["token"]

    def fail(*args):
        raise OSError("disk failed")

    monkeypatch.setattr(store, "_append_record", fail)
    with pytest.raises(OSError):
        await app.decide_approval(sid, token, "approve", config, store=store)
    assert not (tmp_path / "approved.txt").exists()
    assert store.load(sid).stop_reason == "requires_approval"


async def test_result_save_failure_never_reexecutes_command(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    token = (await app.approval_details(sid, config, store=store))["token"]

    def fail(*args):
        raise OSError("result save failed")

    monkeypatch.setattr(store, "finish_approval", fail)
    with pytest.raises(OSError):
        await app.decide_approval(sid, token, "approve", config, store=store)
    assert (tmp_path / "approved.txt").read_text() == "approved"
    assert store.pending(sid).get("approval_token") == token
    with pytest.raises(UncertainSessionError):
        await app.decide_approval(sid, token, "approve", config, store=store)


async def test_standalone_cli_inspects_and_cancels_with_token(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from coding_agent.host.main import app as cli_app
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(store.root))
    token = (await app.approval_details(sid, config, store=store))["token"]
    cli = CliRunner()
    command = ["approval", sid, "--sessions-dir", str(store.root)]
    shown = await asyncio.to_thread(cli.invoke, cli_app, command)
    assert shown.exit_code == 0 and token in shown.output
    cancelled = await asyncio.to_thread(cli.invoke, cli_app, [*command, "--decision", "cancel", "--token", token])
    assert cancelled.exit_code == 1
    assert not (tmp_path / "approved.txt").exists()
    assert store.load(sid).stop_reason == "requires_approval"


def test_redacted_binding_is_rejected_instead_of_reauthorizing(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, "echo sk-sensitive-value # rm")
    shell = str(resolve_bash(None))
    with store.claim(sid):
        token = store.approval(sid, shell)["token"]
        store.choose_approval(sid, token, shell, "cancel")
    archive = store.export(sid, tmp_path / "redacted.jsonl")
    assert "sk-sensitive-value" not in archive.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        store.import_session(archive)


async def test_stripping_approval_metadata_preserves_compaction_boundaries(monkeypatch):
    from coding_agent.plugins.context.summary import strategy as context
    captured = []

    async def local_summary(messages, policy, **kwargs):
        captured.extend(messages)
        return context.SummaryResult(text="历史摘要")

    monkeypatch.setattr(context, "summarize", local_summary)
    messages = [
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "old" * 2000},
        {"role": "user", "content": "followup"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "a", "content": "needs approval", "approval_required": True},
    ]
    policy = context.SummaryContext(CompactPolicy(2000), None)
    view = await policy(messages, [])
    assert policy.summary_until == 2
    assert captured == messages[:2]
    assert view[-1]["tool_call_id"] == "a" and "approval_required" not in view[-1]


@pytest.mark.parametrize("choice", ["approve", "reject"])
async def test_live_model_continues_after_approval_decision(api_config, tmp_path, choice):
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    marker = tmp_path / "approved.txt"
    async with asyncio.timeout(90):
        state = await app.run_task(
            "Call bash once with the exact command: printf approved > approved.txt # rm\n"
            "After the approval decision, respond without making any further tool calls.",
            config, store=store)
        assert state.stop_reason == "requires_approval"
        assert not marker.exists()
        details = await app.approval_details(state.session_id, config, store=store)
        result = await app.decide_approval(state.session_id, details["token"], choice, config, store=store)
        assert marker.exists() == (choice == "approve")
        assert result.finished and result.step > state.step and result.turn_start_step == state.turn_start_step
        assert not store.pending(state.session_id)


@pytest.mark.parametrize(("full_screen", "choice", "context_changes"), [
    (False, "approve", False), (False, "reject", False), (False, "escape", False),
    (False, "approve", True), (False, "reject", True), (False, "escape", True),
    (True, "approve", False),
])
async def test_approval_menu_only_uses_the_displayed_request(tmp_path_factory, monkeypatch, full_screen, choice, context_changes):
    from io import StringIO
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output
    from rich.console import Console
    from coding_agent.plugins.entry import terminal as cli

    # Keep the displayed working directory on one row of the 80-column test terminal.
    tmp_path = tmp_path_factory.mktemp("menu")
    store = SessionStore(tmp_path / "sessions")
    command = "printf approved >> approved.txt # rm " + "x" * 1800 + " END_OF_COMMAND"
    sid = paused(store, tmp_path, command)
    marker = tmp_path / "approved.txt"
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    terminal = StringIO()
    details = StringIO()
    output = Vt100_Output(terminal, lambda: Size(rows=24, columns=80), term="xterm-256color", enable_cpr=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli, "console", Console(file=details, force_terminal=True, width=80))
    continued = []

    async def continue_task(task, config, store, state, **kwargs):
        assert config.max_steps is None
        continued.append(state.messages[-1]["content"])
        if choice == "approve":
            assert marker.read_text() == "approved"
            assert "exit_code=0" in continued[-1]
        else:
            assert not marker.exists()
            assert "用户拒绝" in continued[-1]
        return state

    async def wait_for(condition):
        async with asyncio.timeout(5):
            while not condition():
                if task.done():
                    task.result()
                    pytest.fail("chat exited before reaching the expected state")
                await asyncio.sleep(.01)

    monkeypatch.setattr(app, "_execute", continue_task)
    select = {"approve": "\x1b[A\r", "reject": "\x1b[B\r", "escape": "\x1b"}[choice]
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        task = asyncio.create_task(cli.chat(config, session_id=sid, full_screen=full_screen))
        try:
            await wait_for(lambda: "Esc 拒绝" in terminal.getvalue())
            assert "允许（仅本次）" in terminal.getvalue()
            assert f"工作目录  {tmp_path.resolve()}" in terminal.getvalue()
            assert "printf approved >> approved.txt" in terminal.getvalue()
            assert "approval_token=" not in terminal.getvalue()
            assert not marker.exists()
            assert store.load(sid).stop_reason == "requires_approval"

            pipe.send_text("\r\x1b[200~/approve 同意本次执行\x1b[201~\r")
            pipe.send_text("\x1b[6~")  # PageDown
            await wait_for(lambda: "END_OF_COMMAND" in terminal.getvalue())
            assert not marker.exists() and not continued
            if context_changes:
                directory = f"工作目录  {tmp_path.resolve()}"
                shown = terminal.getvalue().count(directory)
                monkeypatch.setenv("LI_AGENT_TEST_APPROVAL_ENV", "changed after display")
                pipe.send_text(select)
                await wait_for(lambda: "审批请求已变化" in details.getvalue())
                await wait_for(lambda: terminal.getvalue().count(directory) > shown)
                assert not marker.exists() and not continued
                assert store.load(sid).stop_reason == "requires_approval"

            pipe.send_text(select)
            await wait_for(lambda: "本次审批决定已处理" in terminal.getvalue())
            assert len(continued) == 1
            pipe.send_text("/exit\r")
            await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    journal = (store.root / f"{sid}.jsonl").read_text(encoding="utf-8")
    assert journal.count('"approval_choice"') == 1
    assert journal.count('"approval_result"') == (1 if choice == "approve" else 0)


def test_ctrl_o_expands_long_tool_arguments_fully():
    """FIX-007：Ctrl+O 展开后长参数中段可读（折叠仍保留头尾）。"""
    from coding_agent.host.console.transcript import Transcript
    from agent_core.tools import ToolResult
    command = "echo " + " ".join(f"arg{i:02d}" for i in range(40)) + " END_MARKER # rm"
    view = Transcript(interactive=True)
    view.tool(dict(tool_call_id="c", tool_name="bash", arguments=json.dumps({"command": command}),
                   skipped=False))
    view.tool(dict(tool_call_id="c", tool_name="bash", skipped=False, elapsed=0,
                   result=ToolResult(False, "需要审批", {"requires_approval": True})), ended=True)
    folded = "\n".join(view.ansi_lines(80))
    assert "省略" in folded
    view.toggle_tool()
    expanded = "\n".join(view.ansi_lines(80))
    assert "arg20" in expanded and "省略" not in expanded


async def test_empty_stop_after_approval_does_not_repeat_command(tmp_path, monkeypatch):
    from agent_ai.types import StreamEvent

    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, "printf once >> approved.txt # rm")
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused",
                    workspace=str(tmp_path), use_summary=False)
    requests = []

    async def stream(messages, schemas, **kwargs):
        requests.append(bool(schemas))
        if not schemas:
            yield StreamEvent("text_delta", text="命令执行完毕")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    details = await app.approval_details(sid, config, store=store)
    state = await app.decide_approval(sid, details["token"], "approve", config, store=store)
    assert requests == [True, False]
    assert (tmp_path / "approved.txt").read_text() == "once"
    assert not (tmp_path / "should-not-exist").exists()
    assert state.finished and store.load(sid).messages[-1]["content"] == "命令执行完毕"
    assert store.pending(sid) is None


async def test_approval_rechecks_installed_source_after_notification(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config("unused", "http://127.0.0.1:1", "test", workspace=str(tmp_path))
    details = await app.approval_details(sid, config, store=store)
    events = []

    async def observe(event):
        events.append(event.kind)
        if event.kind == "tool_start":
            monkeypatch.setattr(approvals, "source_current", lambda _: False)

    async def inspect(task, actual_config, actual_store, initial, **kwargs):
        return initial

    monkeypatch.setattr(app, "_execute", inspect)
    state = await app.decide_approval(sid, details["token"], "approve", config, store=store, on_event=observe)
    assert "tool_start" in events and not (tmp_path / "approved.txt").exists()
    assert "来源或权限已变化" in state.messages[-1]["content"]
