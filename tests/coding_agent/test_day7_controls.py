import asyncio

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from typer.testing import CliRunner

from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.main import app as cli_app
from coding_agent.plugins.entry.run_input import RunInput
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore


def completed(store, workspace):
    sid = store.new_session("任务", workspace=workspace)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "完成"})
    state.step = 1
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    return sid


def test_memory_store_reuses_session_operations_without_creating_logs(tmp_path):
    root = tmp_path / "sessions"
    store = MemorySessionStore(root)
    sid = completed(store, tmp_path)
    store.set_name(sid, "临时")
    child = store.fork(sid)
    assert store.describe(child)["parent_session_id"] == sid
    assert store.history(child)[0]["turn"] == 1
    archive = store.export(child, tmp_path / "export.jsonl")
    imported = store.import_session(archive)
    assert store.load(imported).finished
    with store.claim(sid):
        with pytest.raises(RuntimeError):
            with store.claim(sid):
                pass
    assert not root.exists()
    assert len(store.list_sessions()) == 3


def test_temporary_run_uses_normal_cli_without_persistent_session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "8001")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    result = CliRunner().invoke(cli_app, ["run", "任务", "--temporary"])
    assert result.exit_code == 1, result.output
    assert "context_overflow" in result.output
    assert not (tmp_path / ".agent-sessions").exists()


async def test_steering_pauses_before_request_and_keeps_budget_on_append(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path))
    state = await app.run_task("原任务", config, store=store, has_steering=lambda: True)
    assert state.stop_reason == "steered" and state.step == 0 and not state.finished
    saved = []

    async def inspect_execute(task, config, actual_store, initial, **kwargs):
        assert actual_store.load(initial.session_id) == initial
        assert initial.messages[-1]["content"] == "新方向"
        assert initial.turn_start_step == state.turn_start_step
        assert initial.step == state.step
        return initial

    monkeypatch.setattr(app, "_execute", inspect_execute)
    await app.submit_turn(state.session_id, "新方向", config, store=store, steering=True,
                          on_user_saved=lambda: saved.append(True))
    assert saved == [True]


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools"])
async def test_steering_does_not_bypass_protected_states(tmp_path, reason):
    store = MemorySessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    before = store.load(sid)
    with pytest.raises(ValueError):
        await app.submit_turn(sid, "新方向", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store, steering=True)
    assert store.load(sid) == before


async def test_cancel_after_user_save_acknowledges_exactly_once(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    written = asyncio.Event()
    disk = app._disk
    acknowledged = []

    async def delayed(function, *args, **kwargs):
        result = await disk(function, *args, **kwargs)
        if function == store.append_step:
            written.set()
            await asyncio.Event().wait()
        return result

    monkeypatch.setattr(app, "_disk", delayed)
    task = asyncio.create_task(app.submit_turn(
        sid, "排队要求", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store,
        on_user_saved=lambda: acknowledged.append(True),
    ))
    await asyncio.wait_for(written.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert acknowledged == [True]
    with store.claim(sid):
        assert store.load(sid).messages[-1]["content"] == "排队要求"


async def test_failed_user_save_keeps_queued_input(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    original = store.load(sid)
    inputs = RunInput()
    inputs.accept("/follow 保留这项工作")

    def fail(*args):
        raise OSError("write failed")

    monkeypatch.setattr(store, "append_step", fail)
    with pytest.raises(OSError):
        await app.submit_turn(sid, inputs.followups[0], Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"),
                              store=store, on_user_saved=inputs.followups.popleft)
    assert list(inputs.followups) == ["保留这项工作"]
    assert store.load(sid) == original
    inputs.take()
    assert inputs.draft == "保留这项工作"


async def test_write_error_after_complete_record_does_not_duplicate_queue(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    inputs = RunInput()
    inputs.accept("/follow 已完整保存的要求")
    append = store.append_step

    def fail_after_save(*args):
        append(*args)
        raise OSError("fsync failed after record write")

    monkeypatch.setattr(store, "append_step", fail_after_save)
    with pytest.raises(OSError):
        await app.submit_turn(sid, inputs.followups[0], Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"),
                              store=store, on_user_saved=inputs.followups.popleft)
    assert not inputs.followups
    assert store.load(sid).messages[-1]["content"] == "已完整保存的要求"


async def test_running_input_queues_messages_and_ctrl_c_cleans_up():
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = chat_cli.new_prompt()
        inputs = RunInput()
        cleaned = asyncio.Event()
        cleanup_started = asyncio.Event()
        release_cleanup = asyncio.Event()

        async def working():
            try:
                await asyncio.Event().wait()
            finally:
                cleanup_started.set()
                await release_cleanup.wait()
                cleaned.set()

        task = asyncio.create_task(inputs.run(working(), prompt))
        async with asyncio.timeout(5):
            pipe.send_text("/follow 之后处理\r/steer 修改方向\r")
            while not inputs.steering or not inputs.followups:
                await asyncio.sleep(0.01)
            pipe.send_text("\x03")
            await cleanup_started.wait()
            pipe.send_text("\x03")
            await asyncio.sleep(0.02)
            release_cleanup.set()
            assert await task is None
        assert cleaned.is_set()
        assert list(inputs.steering) == ["修改方向"]
        assert list(inputs.followups) == ["之后处理"]
        inputs.take("follow")
        assert inputs.draft == "之后处理"

        draft_inputs = RunInput()
        prompt = chat_cli.new_prompt()
        finished = asyncio.Event()

        async def finishing():
            await finished.wait()
            return "finished"

        task = asyncio.create_task(draft_inputs.run(finishing(), prompt))
        async with asyncio.timeout(5):
            pipe.send_text("尚未提交")
            while prompt.default_buffer.text != "尚未提交":
                await asyncio.sleep(0.01)
            finished.set()
            assert await task == "finished"
        assert draft_inputs.draft == "尚未提交"


async def test_live_temporary_chat_handles_steering_and_followup(api_config, tmp_path, monkeypatch):
    from dataclasses import replace
    (tmp_path / "note.txt").write_text("note", encoding="utf-8")
    inputs = RunInput()
    monkeypatch.setattr(chat_cli, "RunInput", lambda: inputs)
    renderer = chat_cli.StreamRenderer
    queued = False

    class Observer(renderer):
        def __call__(self, event):
            nonlocal queued
            super().__call__(event)
            if not queued and event.kind == "tool_end":
                queued = True
                inputs.steering.append("Do not use tools. Remember code PINE-591 and reply exactly DIRECTED.")
                inputs.followups.append("Do not use tools. Reply with the code I asked you to remember.")

    store = MemorySessionStore(tmp_path / "no-session-files")
    monkeypatch.setattr(chat_cli, "MemorySessionStore", lambda root: store)
    monkeypatch.setattr(chat_cli, "StreamRenderer", Observer)
    messages = iter(["Call read exactly once for note.txt, then describe it.", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = replace(api_config, workspace=str(tmp_path), max_steps=6)
    async with asyncio.timeout(90):
        await chat_cli.chat(config, temporary=True)
    [sid] = store.list_sessions()
    state = store.load(sid)
    assert state.finished and "PINE-591" in state.messages[-1]["content"]
    assert len([m for m in state.messages if m["role"] == "user"]) == 3
    assert [item["turn"] for item in store.history(sid)] == [1, 2]
    assert not inputs.steering and not inputs.followups
    assert not store.root.exists()


def test_memory_and_disk_share_jsonl_and_isolate_open_snapshots(tmp_path):
    exports = []
    for store_type in (SessionStore, MemorySessionStore):
        store = store_type(tmp_path / store_type.__name__)
        sid = store.new_session("任务\n第二行\u2028尾", workspace=tmp_path, initial_model="alternate")
        with store._open_log(sid) as snapshot:
            before = snapshot.read()
            store.set_name(sid, "新名字")
            if store_type is MemorySessionStore:
                assert not snapshot.read()
                assert not store.root.exists()
        data = store.export(sid, tmp_path / f"{sid}.jsonl").read_bytes()
        assert data.startswith(before) and len(data) > len(before)
        exports.append(data.replace(sid.encode(), b"SESSION"))
    assert exports[0] == exports[1]
