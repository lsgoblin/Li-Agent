"""消息分叉的存储边界与真实交互验收。"""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from typer.testing import CliRunner

from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.main import app as cli_app
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def history(store, workspace):
    sid = store.new_session("初始要求", workspace=workspace)
    state = store.load(sid)
    state.messages.extend([
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "read-1", "type": "function", "function": {"name": "read", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "read-1", "content": "工具结果"},
    ])
    state.step, state.tokens_in, state.tokens_out = 1, 10, 3
    state.stop_reason = "steered"
    store.append_step(sid, state)
    state = state.steer("方向调整\n保留中文")
    store.append_step(sid, state)
    steering_point = deepcopy(state)
    state.messages.append({"role": "assistant", "content": "调整后完成"})
    state.step, state.tokens_in, state.tokens_out = 2, 20, 6
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    state = state.next_turn("追问原文")
    store.append_step(sid, state)
    followup_point = deepcopy(state)
    state.messages.append({"role": "assistant", "content": "源分支的未来答案"})
    state.step, state.tokens_in, state.tokens_out = 3, 30, 9
    state.summary, state.summary_until = "包含未来答案的摘要", 5
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    store.set_name(sid, "命名会话")
    return sid, steering_point, followup_point


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
def test_message_points_keep_exact_safe_prefix_and_budget(tmp_path, store_type):
    store = store_type(tmp_path / "sessions")
    sid, steer, follow = history(store, tmp_path)
    original = store.load(sid)
    assert [p["message"] for p in store.user_history(sid)] == [1, 4, 6]
    for number, expected in [(4, steer), (6, follow)]:
        child = store.fork(sid, message=number)
        assert store.load(child) == replace(expected, session_id=child)
        assert store.describe(child)["parent_message"] == number
        assert store.describe(child)["parent_turn"] is None
        assert store.describe(child)["stop_reason"] == "fork_draft"
        assert store.describe(child)["name"] == "命名会话"
        assert store.workspace(child) == str(tmp_path)
        assert store.draft_prompt(child) == expected.messages[-1]["content"]
        assert "未来" not in store.load(child).summary
        with store.claim(child):
            submitted = store.submit_draft(child, "改写后的消息")
        assert submitted.messages[:-1] == expected.messages[:-1]
        assert submitted.turn_start_step == expected.turn_start_step
        assert submitted.step == expected.step and submitted.tokens_in == expected.tokens_in
        assert store.draft_prompt(child) is None
        assert store.load(sid) == original
    if store_type is MemorySessionStore:
        assert not store.root.exists()


def test_first_message_edit_roundtrip_and_fork_again(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    child = store.fork(sid, message=1)
    assert store.load(child).step == 0 and store.load(child).tokens_in == 0
    exported = store.export(child, tmp_path / "draft.jsonl")
    html = store.export(child, tmp_path / "draft.html").read_text(encoding="utf-8")
    assert "fork_draft" in html and "历史原文尚待编辑提交" in html
    child = store.import_session(exported)
    assert store.draft_prompt(child) == "初始要求"
    with store.claim(child):
        state = store.submit_draft(child, "替换初始任务")
        state.messages.append({"role": "assistant", "content": "完成"})
        state.step = 1
        state.finished, state.stop_reason = True, "done"
        store.append_step(child, state)
    store = SessionStore(store.root)
    assert store.user_history(child)[0]["text"] == "替换初始任务"
    grandchild = store.fork(child, message=1)
    assert store.draft_prompt(grandchild) == "替换初始任务"
    assert store.load(grandchild).messages == [{"role": "user", "content": "替换初始任务"}]
    clone = store.fork(child)
    assert store.load(clone) == replace(state, session_id=clone)
    exported = store.export(child, tmp_path / "completed.jsonl")
    imported = store.import_session(exported)
    assert store.load(imported) == replace(state, session_id=imported)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before


@pytest.mark.parametrize("message", [0, -1, True, 2, 3, 99])
def test_invalid_message_selection_publishes_nothing(tmp_path, message):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    with pytest.raises(ValueError):
        store.fork(sid, message=message)
    with pytest.raises(ValueError):
        store.fork(sid, message=1, turn=1)
    assert store.list_sessions() == [sid]


async def test_draft_blocks_automatic_execution_and_corrupt_transitions(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4)
    state = store.load(child)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path))
    with pytest.raises(ValueError, match="不能 resume"):
        await app.resume_task(child, config, store=store)
    with pytest.raises(ValueError, match="不能 compact"):
        await app.compact_session(child, config, store=store)
    with pytest.raises(ValueError, match="尚待编辑"):
        store.append_step(child, state)
    with pytest.raises(ValueError, match="尚待编辑"):
        store.begin_tools(child, state)
    assert store.draft_prompt(child) == "方向调整\n保留中文"
    raw = (store.root / f"{child}.jsonl").read_bytes()
    for record in [{"fork_draft": True}, {"fork_prompt": ""}, {"state": {}}]:
        with pytest.raises(ValueError):
            store._parse(child, raw + (json.dumps(record) + "\n").encode())
    normal = (store.root / f"{sid}.jsonl").read_bytes()
    for record in [{"fork_draft": True}, {"fork_prompt": "不能篡改已执行消息"}]:
        with pytest.raises(ValueError):
            store._parse(sid, normal + (json.dumps(record) + "\n").encode())


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools", "cancelled"])
def test_message_fork_keeps_source_stop_protection(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    with pytest.raises(ValueError):
        store.fork(sid, message=1)
    state.stop_reason = ""
    # 独立会话模拟未决执行前日志；不能通过选择更早消息绕过。
    pending = store.new_session("任务", workspace=tmp_path)
    state = store.load(pending)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "w", "type": "function", "function": {"name": "write", "arguments": "{}"}},
    ]})
    store.begin_tools(pending, state)
    with pytest.raises(UncertainSessionError):
        store.fork(pending, message=1)


async def test_offline_cli_chat_restore_draft_without_model(tmp_path, monkeypatch, capsys):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    result = CliRunner().invoke(cli_app, ["history", sid, "--messages", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0 and "message=4" in result.output
    result = CliRunner().invoke(cli_app, ["fork", sid, "--message", "4", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    [child] = [s for s in store.list_sessions() if s != sid]
    shown = CliRunner().invoke(cli_app, ["show", child, "--sessions-dir", str(store.root)])
    assert shown.exit_code == 0 and "parent_message=4" in shown.output and "fork_draft" in shown.output
    seen = []
    commands = iter(["/history --messages", "/tree", "/exit"])

    class Input:
        async def prompt_async(self, default=""):
            seen.append(default)
            return next(commands)

    monkeypatch.setattr(cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await cli.chat(config, session_id=child)
    assert seen == ["方向调整\n保留中文"] * 3
    assert store.draft_prompt(child) == "方向调整\n保留中文"
    assert "来源消息=4" in capsys.readouterr().out
    commands = iter(["/fork --message 1", "/exit"])
    await cli.chat(config, session_id=sid)
    assert seen[-1] == "初始要求"


async def test_native_chat_prefills_multiline_draft_without_executing(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        monkeypatch.setattr(cli, "new_prompt", lambda: prompt)
        task = asyncio.create_task(cli.chat(config, session_id=child))
        try:
            async with asyncio.timeout(5):
                while not prompt.app.is_running or prompt.default_buffer.text != "方向调整\n保留中文":
                    await asyncio.sleep(0.02)
                # 原生输入区确实收到多行原文；EOF 退出时不能执行它。
                prompt.app.exit(exception=EOFError)
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert store.draft_prompt(child) == "方向调整\n保留中文"


async def test_draft_submission_write_failure_and_saved_cancel(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=1)
    append = store._append_record
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path))

    def fail(*args):
        raise OSError("disk failed")

    monkeypatch.setattr(store, "_append_record", fail)
    with pytest.raises(OSError):
        await app.submit_turn(child, "新要求", config, store=store)
    assert store.draft_prompt(child) == "初始要求"

    def cancel_after_save(*args):
        append(*args)
        raise asyncio.CancelledError

    monkeypatch.setattr(store, "_append_record", cancel_after_save)
    saved = []
    with pytest.raises(asyncio.CancelledError):
        await app.submit_turn(child, "已保存的要求", config, store=store, on_user_saved=lambda: saved.append(True))
    assert saved == [True]
    assert store.draft_prompt(child) is None
    assert store.load(child).messages[-1]["content"] == "已保存的要求"


async def test_live_message_fork_edit_continue_and_reopen(api_config, tmp_path, monkeypatch):
    config = replace(api_config, workspace=str(tmp_path), max_steps=5, use_summary=False)
    store = SessionStore(config.session_dir)
    first = await app.run_task("Do not use tools. Remember code MAPLE-417 and reply exactly SAVED.", config, store=store)
    assert first.finished
    source = await app.submit_turn(first.session_id, "Do not use tools. Reply exactly SOURCE-ONLY.", config, store=store)
    assert source.finished
    point = store.user_history(source.session_id)[1]["message"]
    commands = iter([f"/fork --message {point}", "Do not use tools. Reply only with the code I asked you to remember.", "/exit"])
    drafts = []

    class Input:
        async def prompt_async(self, default=""):
            drafts.append(default)
            return next(commands)

    monkeypatch.setattr(cli, "new_prompt", Input)
    async with asyncio.timeout(90):
        await cli.chat(config, session_id=source.session_id)
    [child] = [s for s in store.list_sessions() if s != source.session_id]
    state = store.load(child)
    assert state.finished and "MAPLE-417" in state.messages[-1]["content"]
    assert drafts[1] == "Do not use tools. Reply exactly SOURCE-ONLY."
    assert not any(m.get("content") == "SOURCE-ONLY" for m in state.messages)
    assert state.messages[:len(first.messages)] == first.messages
    assert state.step > first.step and state.tokens_in > first.tokens_in
    commands = iter(["Do not use tools. Reply only with the remembered code again.", "/exit"])
    async with asyncio.timeout(90):
        await cli.chat(config, session_id=child)
    reopened = store.load(child)
    assert reopened.finished and "MAPLE-417" in reopened.messages[-1]["content"]
    assert reopened.messages[:len(state.messages)] == state.messages
    assert store.load(source.session_id) == source


async def test_live_steering_and_first_message_forks(api_config, tmp_path):
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    (tmp_path / "note.txt").write_text("BIRCH-682", encoding="utf-8")
    tools_finished = False

    def observe(event):
        nonlocal tools_finished
        if event.kind == "tool_end":
            tools_finished = True

    async with asyncio.timeout(90):
        paused = await app.run_task("Call read for note.txt, then describe the file.", config, store=store,
                                    on_event=observe, has_steering=lambda: tools_finished)
        assert paused.stop_reason == "steered"
        source = await app.submit_turn(paused.session_id, "Do not use tools. Reply exactly ORIGINAL-DIRECTION.",
                                       config, store=store, steering=True)
        assert source.finished
        point = store.user_history(source.session_id)[1]["message"]
        child = store.fork(source.session_id, message=point)
        before = store.load(child)
        assert before.step == paused.step and before.turn_start_step == paused.turn_start_step
        assert any(m["role"] == "tool" and "BIRCH-682" in m["content"] for m in before.messages)
        result = await app.submit_turn(child, "Do not use tools. Reply only with the code read from note.txt.", config, store=store)
        assert result.finished and "BIRCH-682" in result.messages[-1]["content"]
        assert result.turn_start_step == paused.turn_start_step
        first = store.fork(source.session_id, message=1)
        result = await app.submit_turn(first, "Do not use tools. Reply exactly FIRST-EDIT.", config, store=store)
        assert result.finished and "FIRST-EDIT" in result.messages[-1]["content"]
        assert result.messages[0]["content"] == "Do not use tools. Reply exactly FIRST-EDIT."
        assert len([m for m in result.messages if m["role"] == "user"]) == 1
        assert store.load(source.session_id) == source


def test_history_and_export_use_one_validated_log_snapshot(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    path = store._path(sid)
    original = path.read_bytes()
    with path.open("ab") as file:
        file.write(b'{"name":')
    opened = []
    open_log = store._open_log

    def track(session_id):
        opened.append(session_id)
        return open_log(session_id)

    monkeypatch.setattr(store, "_open_log", track)
    assert store.history(sid)
    assert store.user_history(sid)
    assert store.message_nodes(sid)
    assert store.fork(sid, node=1)
    exported = store.export(sid, tmp_path / "history.jsonl")
    assert opened == [sid] * 5
    assert list(map(json.loads, exported.read_bytes().splitlines())) == list(map(json.loads, original.splitlines()))
