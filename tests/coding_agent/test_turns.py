"""新轮状态、预算、存储与阻断边界；不构造模型响应。"""

from copy import deepcopy
from dataclasses import asdict, replace
from functools import partial
import json

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry
from coding_agent.host.runtime import submit_turn
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def completed(store, workspace):
    sid = store.new_session("first", workspace=workspace)
    state = AgentState(
        messages=[{"role": "user", "content": "first"},
                  {"role": "assistant", "content": "done"}],
        step=4, tokens_in=100, tokens_out=20, recent_actions=["edit:a.py"],
        finished=True, stop_reason="done", session_id=sid,
    )
    store.append_step(sid, state)
    return state


def test_next_turn_roundtrip_and_legacy_snapshot(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    first = completed(store, tmp_path)
    original = deepcopy(first)
    # 实际旧版磁盘记录没有新增字段，读取后仍从第 0 步计算预算。
    path = store.root / f"{first.session_id}.jsonl"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    legacy = asdict(first)
    legacy.pop("turn_start_step")
    records[-1] = {"state": legacy}
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    assert store.load(first.session_id) == first
    second = first.next_turn("补测试\nassert add(1, 2) == 3")
    assert first == original
    assert second.turn_start_step == second.step == 4
    assert not second.finished and second.stop_reason == "" and second.recent_actions == []
    assert (second.tokens_in, second.tokens_out) == (100, 20)
    store.append_step(first.session_id, second)
    assert SessionStore(store.root).load(first.session_id) == second


async def test_second_turn_resume_keeps_budget_and_counters():
    initial = AgentState(messages=[{"role": "user", "content": "first"},
                                   {"role": "assistant", "content": "done"}],
                         step=4, finished=True, stop_reason="done").next_turn("second")
    def overflow(messages, schemas):
        assert messages[-1]["content"] == "second"
        raise OverflowError("no request")

    ready = await run("first", stream=partial(stream_chat, api_key="unused"),
                      tools=ToolRegistry(), initial_state=initial, max_steps=2,
                      prepare_messages=overflow)
    assert ready.stop_reason == "context_overflow" and ready.step == 4
    initial.step = 6
    initial.stop_reason = "max_steps"
    state = await run("first", stream=partial(stream_chat, api_key="unused"),
                      tools=ToolRegistry(), initial_state=initial, max_steps=2)
    assert state == initial  # 不请求模型，不能因恢复获得新的两步。


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools",
                                  "max_steps", "cancelled", "model_error:OSError"])
async def test_unfinished_session_cannot_submit_turn(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("first", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    path = store.root / f"{sid}.jsonl"
    original = path.read_bytes()
    with pytest.raises(ValueError, match="正常完成"):
        await submit_turn(sid, "second", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert path.read_bytes() == original


@pytest.mark.parametrize("prompt", ["", " \n", None])
def test_empty_prompt_is_rejected(tmp_path, prompt):
    store = SessionStore(tmp_path / "sessions")
    with pytest.raises(ValueError, match="非空"):
        completed(store, tmp_path).next_turn(prompt)


def test_store_rejects_budget_reset_and_hidden_turn(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    first = completed(store, tmp_path)
    second = first.next_turn("second")
    store.append_step(first.session_id, second)
    for bad in [replace(second, turn_start_step=0),
                replace(second, messages=second.messages + [{"role": "user", "content": "third"}])]:
        with pytest.raises(ValueError):
            store.append_step(first.session_id, bad)
    assert store.load(first.session_id) == second


async def test_submit_respects_lock_and_pending_tools(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    first = completed(store, tmp_path)
    sid = first.session_id
    with store.claim(sid):
        with pytest.raises(RuntimeError, match="另一个进程"):
            await submit_turn(sid, "second", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    second = first.next_turn("second")
    store.append_step(sid, second)
    second.step += 1
    second.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "edit1", "function": {"name": "edit", "arguments": "{}"}},
    ]})
    store.begin_tools(sid, second)
    with pytest.raises(UncertainSessionError):
        await submit_turn(sid, "third", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)


async def test_new_request_is_saved_before_execution(tmp_path, monkeypatch):
    from coding_agent.host import runtime as app

    store = SessionStore(tmp_path / "sessions")
    first = completed(store, tmp_path)

    async def failing_execute(task, config, actual_store, initial, *, on_event=None, runtime=None):
        assert runtime.catalog is not None
        assert task == "first" and config.workspace == str(tmp_path.resolve())
        assert asdict(actual_store.load(first.session_id)) == asdict(initial)
        assert initial.messages[-1] == {"role": "user", "content": "second"}
        raise OSError("pre-request failure")

    monkeypatch.setattr(app, "_execute", failing_execute)
    with pytest.raises(OSError, match="pre-request"):
        await submit_turn(first.session_id, "second", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace="missing"), store=store)
    with store.claim(first.session_id):
        assert store.load(first.session_id).turn_start_step == 4
