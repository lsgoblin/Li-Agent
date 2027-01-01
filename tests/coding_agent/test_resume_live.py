"""真实模型完成修改、暂停、恢复；不构造模型响应。"""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json

import pytest
from coding_agent.host import lifecycle as harness_runtime

from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.core.context import group_messages


TASK = (
    "Use edit exactly ONCE to replace version=1 with version=2 in target.txt. "
    "Make edit your FIRST and ONLY tool call in the first response; do not read before it. "
    "After receiving the edit result, read target.txt to verify version=2, then finish. "
    "Do not repeat a successful edit, including after a pause."
)


async def test_live_resume_keeps_workspace_history_steps_and_does_not_repeat_edit(api_config, tmp_path, monkeypatch):
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "home")
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "target.txt").write_text("version=1\n", encoding="utf-8")
    rules = workspace / "AGENTS.md"
    rules.write_text("Preserve files unrelated to the task.", encoding="utf-8")
    wrong = tmp_path / "other"
    wrong.mkdir()
    (wrong / "target.txt").write_text("DO-NOT-TOUCH", encoding="utf-8")
    (wrong / "AGENTS.md").write_bytes(b"\xff")
    store = SessionStore(tmp_path / "sessions")
    real_registry = harness_runtime.build_default_registry
    edits = []

    def observed_registry(path, **options):
        assert str(workspace.resolve()) == str(path)
        registry = real_registry(path, **options)
        edit = registry.get("edit")
        execute = edit.execute
        async def observed_edit(**kwargs):
            sid = store.list_sessions()[0]
            assert store.pending(sid) is not None
            with pytest.raises(UncertainSessionError):
                store.load(sid)
            edits.append(deepcopy(kwargs))
            return await execute(**kwargs)
        edit.execute = observed_edit
        return registry

    monkeypatch.setattr(harness_runtime, "build_default_registry", observed_registry)
    config = replace(api_config, workspace=str(workspace), max_steps=1, use_summary=False)
    events = []
    async with asyncio.timeout(180):
        first = await app.run_task(TASK, config, store=store, on_event=events.append)
        assert first.stop_reason == "max_steps" and first.step == 1
        assert (workspace / "target.txt").read_text(encoding="utf-8") == "version=2\n"
        saved = store.load(first.session_id)
        assert saved == first and store.pending(first.session_id) is None
        final = await app.resume_task(
            first.session_id, replace(config, max_steps=5, workspace=str(wrong)),
            store=store, on_event=events.append,
        )
    assert [event.data["rule_files"] for event in events if "rule_files" in event.data] == [
        (rules.as_posix(),), (rules.as_posix(),),
    ]
    assert final.finished, final.stop_reason
    assert final.step > first.step
    assert final.tokens_in > first.tokens_in and final.tokens_out > first.tokens_out
    assert final.messages[:len(first.messages)] == first.messages
    assert len(edits) == 1
    assert any(call["function"]["name"] == "read"
               for m in final.messages for call in m.get("tool_calls", []))
    group_messages(final.messages)
    assert store.load(final.session_id) == final
    assert (wrong / "target.txt").read_text(encoding="utf-8") == "DO-NOT-TOUCH"
    records = [json.loads(line) for line in
               (store.root / f"{final.session_id}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum("pending" in record for record in records) >= 2


async def test_live_write_succeeded_but_checkpoint_failed_blocks_replay(api_config, tmp_path):
    (tmp_path / "target.txt").write_text("version=1\n", encoding="utf-8")

    class FailingStore(SessionStore):
        def append_step(self, session_id, state):
            if state.step == 1:
                raise OSError("checkpoint failed after edit")
            super().append_step(session_id, state)

    store = FailingStore(tmp_path / "sessions")
    config = replace(api_config, workspace=str(tmp_path), use_summary=False)
    events = []
    async with asyncio.timeout(120):
        with pytest.raises(OSError, match="checkpoint failed"):
            await app.run_task(TASK, config, store=store, on_event=events.append)
    assert events[-1].kind == "run_end"
    assert events[-1].data["stop_reason"] == "checkpoint_error:OSError"
    assert not events[-1].data["persisted"] and not events[-1].data["finished"]
    assert (tmp_path / "target.txt").read_text(encoding="utf-8") == "version=2\n"
    sid = store.list_sessions()[0]
    with pytest.raises(UncertainSessionError):
        store.load(sid)
    async with asyncio.timeout(5):
        with pytest.raises(UncertainSessionError):
            await app.resume_task(sid, replace(config, api_key="unused", base_url="http://127.0.0.1:1"), store=store)
    assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"


async def test_live_cancellation_after_edit_leaves_a_blocking_pending_record(api_config, tmp_path, monkeypatch):
    (tmp_path / "target.txt").write_text("version=1\n", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    real_registry = harness_runtime.build_default_registry
    edited = asyncio.Event()
    cleaned = asyncio.Event()
    events = []

    def observed_registry(path, **options):
        registry = real_registry(path, **options)
        edit = registry.get("edit")
        execute = edit.execute
        async def interrupted_edit(**kwargs):
            await execute(**kwargs)
            edited.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()
        edit.execute = interrupted_edit
        return registry

    monkeypatch.setattr(harness_runtime, "build_default_registry", observed_registry)
    running = asyncio.create_task(app.run_task(
        TASK, replace(api_config, workspace=str(tmp_path), use_summary=False), store=store,
        on_event=events.append,
    ))
    waiting = asyncio.create_task(edited.wait())
    try:
        async with asyncio.timeout(90):
            await asyncio.wait({running, waiting}, return_when=asyncio.FIRST_COMPLETED)
            if running.done():
                result = await running
                pytest.fail(f"未进入真实 edit 的取消窗口：{result.stop_reason}")
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
        assert cleaned.is_set()
        assert events[-1].kind == "run_end"
        assert events[-1].data["stop_reason"] == "interrupted_tools"
        assert events[-1].data["interrupted_tools"] and not events[-1].data["persisted"]
        interrupted = [e for e in events if e.kind == "tool_end"][-1]
        assert interrupted.data["interrupted"] and interrupted.data["result"] is None
        assert (tmp_path / "target.txt").read_text(encoding="utf-8") == "version=2\n"
        sid = store.list_sessions()[0]
        with store.claim(sid):
            with pytest.raises(UncertainSessionError):
                store.load(sid)
    finally:
        running.cancel()
        waiting.cancel()
        await asyncio.gather(running, waiting, return_exceptions=True)
