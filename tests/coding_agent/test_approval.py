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
    assert "标识已变化" in capsys.readouterr().out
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
        commands = iter(["/approval", f"/approve {details['token']}", "/exit"])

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
