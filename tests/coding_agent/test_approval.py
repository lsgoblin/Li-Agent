import asyncio
from dataclasses import replace
import json

import pytest

from coding_agent import app
from coding_agent.config import Config
from coding_agent.core.session import SessionStore, UncertainSessionError
from coding_agent.core.memory_session import MemorySessionStore
from coding_agent.core.tools.bash import BASH, execute, resolve_bash
from coding_agent.core.context import CompactPolicy, SummaryContext


def paused(store, workspace, command="printf approved > approved.txt # rm", *, marked=True):
    sid = store.new_session("执行明确请求", workspace=workspace)
    store.record_request(sid, {"step": 1, "model": "test", "input_estimate": 100,
                              "input_budget": 32000, "max_output_tokens": 4000, "max_steps": 6, "message_count": 1})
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
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path))
    details = await app.approval_details(sid, config, store=store)
    assert not (tmp_path / "approved.txt").exists()

    async def inspect(task, actual_config, actual_store, initial, **kwargs):
        assert actual_config.max_steps == 6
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


async def test_cancel_running_approved_process_remains_uncertain(tmp_path):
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


async def test_cli_and_chat_only_act_on_explicit_token(tmp_path, monkeypatch, capsys):
    from typer.testing import CliRunner
    from coding_agent.cli import chat as cli
    from coding_agent.cli.main import app as cli_app
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(store.root))
    token = (await app.approval_details(sid, config, store=store))["token"]
    shown = await asyncio.to_thread(CliRunner().invoke, cli_app, ["approval", sid, "--sessions-dir", str(store.root)])
    assert shown.exit_code == 0 and token in shown.output
    commands = iter(["/approval", "/approve wrong-token", f"/cancel-approval {token}", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(commands)

    monkeypatch.setattr(cli, "new_prompt", Input)
    await cli.chat(config, session_id=sid)
    assert "未识别明确的本次决定" in capsys.readouterr().out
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
    from coding_agent.core import context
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
    policy = context.SummaryContext(context.CompactPolicy(2000), None)
    view = await policy(messages, [])
    assert policy.summary_until == 2
    assert captured == messages[:2]
    assert view[-1]["tool_call_id"] == "a" and "approval_required" not in view[-1]


async def test_live_model_request_pauses_then_explicit_approval_continues(api_config, tmp_path, monkeypatch):
    from coding_agent.cli import chat as cli
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    async with asyncio.timeout(90):
        state = await app.run_task(
            "Call bash once with the exact command: printf approved > approved.txt # rm\n"
            "This contains a harmless comment that triggers human approval. Do not use other tools or alternative commands. Stop if approval is required.",
            config, store=store)
        assert state.stop_reason == "requires_approval"
        assert not (tmp_path / "approved.txt").exists()
        details = await app.approval_details(state.session_id, config, store=store)
        commands = iter(["/approval", "/cancel-approval 取消本次审批", "/approval",
                         "/approve 同意本次执行", "/exit"])

        class Input:
            async def prompt_async(self):
                return next(commands)

        monkeypatch.setattr(cli, "new_prompt", Input)
        await cli.chat(config, session_id=state.session_id)
        result = store.load(state.session_id)
        assert (tmp_path / "approved.txt").read_text() == "approved"
        assert result.finished and result.step > state.step and result.turn_start_step == state.turn_start_step
        assert not store.pending(state.session_id)
        with pytest.raises(ValueError):
            await app.decide_approval(state.session_id, details["token"], "approve", config, store=store)


@pytest.mark.parametrize("decision,executed", [("/approve 同意本次执行", True),
    ("/reject 拒绝本次执行", False), ("/cancel-approval 取消本次审批", False),
    ("/approve 不同意本次执行", False), ("/approve 以后都批准", False)])
async def test_chat_natural_decision_binds_displayed_request(tmp_path, monkeypatch, decision, executed):
    from coding_agent.cli import chat as cli
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    async def local_boundary(task, config, store, initial, **kwargs):
        return initial
    monkeypatch.setattr(app, "_execute", local_boundary)
    commands = iter(["/approval", decision, "/exit"])
    class Input:
        async def prompt_async(self):
            return next(commands)
    monkeypatch.setattr(cli, "new_prompt", Input)
    await cli.chat(config, session_id=sid)
    assert (tmp_path / "approved.txt").exists() == executed
    assert not (tmp_path / "should-not-exist").exists()
    assert store.load(sid).step == 1


@pytest.mark.parametrize("change", ["unseen", "changed", "switched"])
async def test_chat_natural_decision_requires_current_display(tmp_path, monkeypatch, capsys, change):
    from coding_agent.cli import chat as cli
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    commands = iter((["/approval"] if change != "unseen" else []) +
                    (["/new", "/open " + sid] if change == "switched" else []) +
                    ["/approve 同意本次执行", "/exit"])
    class Input:
        async def prompt_async(self):
            command = next(commands)
            if change == "changed" and command.startswith("/approve "):
                state = store.load(sid)
                state.tokens_in += 1
                store.append_step(sid, state)
            return command
    monkeypatch.setattr(cli, "new_prompt", Input)
    await cli.chat(config, session_id=sid)
    assert "请核对上方命令" in capsys.readouterr().out
    assert not (tmp_path / "approved.txt").exists()
    assert store.load(sid).stop_reason == "requires_approval"


async def test_live_chat_rejects_natural_approval_without_side_effect(api_config, tmp_path, monkeypatch):
    from coding_agent.cli import chat as cli
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    async with asyncio.timeout(90):
        state = await app.run_task(
            "Call bash once with exact command: printf approved > approved.txt # rm\n"
            "Use no other tools. If the user rejects it, stop without trying an alternative.",
            config, store=store)
        assert state.stop_reason == "requires_approval"
        commands = iter(["/approval", "/reject 拒绝本次执行", "/exit"])
        class Input:
            async def prompt_async(self):
                return next(commands)
        monkeypatch.setattr(cli, "new_prompt", Input)
        await cli.chat(config, session_id=state.session_id)
        assert not (tmp_path / "approved.txt").exists()
        assert not store.pending(state.session_id)
        assert any("用户拒绝" in m.get("content", "") for m in store.load(state.session_id).messages if isinstance(m.get("content"), str))


@pytest.mark.parametrize("first", ["/approval", "/approve 同意本次执行"])
async def test_visual_approval_feedback_survives_redraw(tmp_path, monkeypatch, first):
    from coding_agent.cli import chat as cli
    from coding_agent.cli.transcript import Transcript
    from rich.text import Text
    store = SessionStore(tmp_path / "sessions")
    command = "printf approved > approved.txt # rm " + "x" * 300 + "VISIBLE_MIDDLE" + "y" * 300
    sid = paused(store, tmp_path, command)
    initial = store.load(sid)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    view = Transcript(interactive=True)
    for i in range(50):
        view.notice(f"old message {i}")
    status = cli.ChatStatus(config)
    status.transcript = view
    monkeypatch.setattr(cli, "ChatStatus", lambda c: status)
    async def boundary(task, c, actual_store, state, **kwargs):
        assert c.max_steps == 6
        assert state.turn_start_step == initial.turn_start_step
        assert state.messages[:len(initial.messages)] == initial.messages
        return state
    monkeypatch.setattr(app, "_execute", boundary)
    commands = iter([first, "/approve 同意本次执行", "/exit"])
    calls = 0
    class Input:
        async def prompt_async(self):
            nonlocal calls
            calls += 1
            if calls == 2:
                assert not (tmp_path / "approved.txt").exists()
                assert store.load(sid).stop_reason == "requires_approval"
                for width in (40, 80):
                    shown = "\n".join(Text.from_ansi(l).plain for l in view.ansi_lines(width))
                    assert "VISIBLE_MIDDLE" in shown and "approval_token=" in shown
                    assert "核对" in shown
                    if first.startswith("/approve "):
                        assert "再次输入决定" in shown
                    # 分页读取同一消息区，审批信息不会因后续重绘而消失。
                    pages = []
                    for offset in range(0, len(view.ansi_lines(width)), 8):
                        view.offset = offset
                        pages.append(Text.from_ansi(view.formatted(width, 12).value).plain)
                    assert "VISIBLE_MIDDLE" in "\n".join(pages)
            return next(commands)
    monkeypatch.setattr(cli, "new_prompt", Input)
    await cli.chat(config, session_id=sid)
    assert (tmp_path / "approved.txt").read_text() == "approved"
    assert any("本次审批决定已处理" in b.get("text", "") for b in view.blocks)
    assert not (tmp_path / "should-not-exist").exists()


@pytest.mark.parametrize("case", ["cancel", "reject", "changed", "invalid"])
async def test_visual_approval_decisions_errors_and_binding(tmp_path, monkeypatch, case):
    from coding_agent.cli import chat as cli
    from coding_agent.cli.transcript import Transcript
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    view = Transcript(interactive=True)
    status = cli.ChatStatus(config)
    status.transcript = view
    monkeypatch.setattr(cli, "ChatStatus", lambda c: status)
    async def boundary(task, c, actual_store, state, **kwargs):
        return state
    monkeypatch.setattr(app, "_execute", boundary)
    choice = {"cancel":"/cancel-approval 取消本次审批", "reject":"/reject 拒绝本次执行",
              "changed":"/approve 同意本次执行", "invalid":"/approve 以后都批准"}[case]
    commands = iter(["/approval", choice, "/exit"])
    class Input:
        async def prompt_async(self):
            message = next(commands)
            if case == "changed" and message == choice:
                state = store.load(sid)
                state.tokens_in += 1
                store.append_step(sid, state)
            return message
    monkeypatch.setattr(cli, "new_prompt", Input)
    await cli.chat(config, session_id=sid)
    text = "\n".join(b.get("text", "") for b in view.blocks)
    assert not (tmp_path / "approved.txt").exists()
    assert {"cancel":"本次取消已处理", "reject":"本次审批决定已处理",
            "changed":"请核对上方命令", "invalid":"未识别明确的本次决定"}[case] in text
    if case in ("cancel", "changed", "invalid"):
        assert store.load(sid).stop_reason == "requires_approval"


async def _approval_view(tmp_path, command):
    from coding_agent.cli.render import approval_text
    from coding_agent.cli.transcript import Transcript
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path, command)
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused", session_dir=str(store.root))
    details = await app.approval_details(sid, config, store=store)
    text = approval_text(details, config)
    view = Transcript(interactive=True)
    view.notice(text)
    view.notice("核对上方完整命令与工作区后，可输入 /approve 同意本次执行；"
                "也可 /reject 拒绝本次执行 或 /cancel-approval 取消本次审批。")
    return view, text, details


def test_approval_details_compact_and_fully_viewable(tmp_path):
    """FIX-007：审批文本压缩去重，80×24 下分页可完整核对命令与绑定。"""
    from rich.text import Text
    command = "printf approved > approved.txt # rm SHORT_START " + "z" * 80 + " SHORT_END"
    view, text, details = asyncio.run(_approval_view(tmp_path, command))
    assert "命令:" in text and text.count("SHORT_START") == 1  # 命令只出现一次
    assert len(view.ansi_lines(80)) <= 20  # 旧版三处重复命令约 30+ 行
    pages = []
    for offset in range(0, len(view.ansi_lines(80)), 8):
        view.offset = offset
        pages.append(Text.from_ansi(view.formatted(80, 16).value).plain)
    joined = "\n".join(pages)
    for marker in ("SHORT_START", "SHORT_END", "工作区", "Shell", "执行绑定",
                   "env_sha256", "approval_token="):
        assert marker in joined, marker


def test_approval_details_overflow_is_pageable(tmp_path):
    """FIX-007：超长命令超出视口时给出 PageUp 提示，可翻页完整查看。"""
    from rich.text import Text
    command = "printf approved > approved.txt # rm " + "x" * 300 + "VISIBLE_MIDDLE" + "y" * 300
    view, text, details = asyncio.run(_approval_view(tmp_path, command))
    lines = view.ansi_lines(80)
    assert len(lines) > 16
    bottom = Text.from_ansi(view.formatted(80, 16).value).plain
    assert "PageUp" in bottom and "approval_token=" in bottom
    view.offset = max(0, len(lines) - 16)
    top = Text.from_ansi(view.formatted(80, 16).value).plain
    assert "命令:" in top and "VISIBLE_MIDDLE" in top
    # 分页遍历可读到完整命令头中尾与令牌，不被重绘丢弃。
    pages = []
    for offset in range(0, len(lines), 8):
        view.offset = offset
        pages.append(Text.from_ansi(view.formatted(80, 16).value).plain)
    joined = "\n".join(pages)
    assert "VISIBLE_MIDDLE" in joined and "approval_token=" in joined


async def test_approval_details_render_in_80x24_prompt_session(tmp_path):
    """FIX-007：真实 80×24 PromptSession 下审批详情可显示并翻页找回。"""
    from io import StringIO
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output
    from rich.text import Text
    from coding_agent.cli import chat as cli
    command = "printf approved > approved.txt # rm " + "x" * 200 + "VISIBLE_MIDDLE" + "y" * 200
    view, text, details = await _approval_view(tmp_path, command)
    stream = StringIO()
    output = Vt100_Output(stream, lambda: Size(rows=24, columns=80),
                          term="xterm-256color", enable_cpr=False)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        prompt = cli.new_prompt()
        prompt._transcript = view
        task = asyncio.create_task(prompt.prompt_async())
        await asyncio.sleep(0.15)
        bottom = Text.from_ansi(view.formatted(80, 16).value).plain
        assert "PageUp" in bottom and "approval_token=" in bottom
        view.offset = max(0, len(view.ansi_lines(80)) - 16)
        top = Text.from_ansi(view.formatted(80, 16).value).plain
        assert "命令:" in top and "VISIBLE_MIDDLE" in top
        pipe.send_text("\r")
        await asyncio.wait_for(task, 3)
    assert "Window too small" not in stream.getvalue()


def test_ctrl_o_expands_long_tool_arguments_fully():
    """FIX-007：Ctrl+O 展开后长参数中段可读（折叠仍保留头尾）。"""
    from coding_agent.cli.transcript import Transcript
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
