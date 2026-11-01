"""JSONL 快照保存、完整性检查和残缺尾行恢复；不请求模型。"""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import re

import pytest

from agent_core.state import AgentState
from coding_agent.core.session import SessionStore


def snapshot(task="检查文件"):
    return AgentState(
        messages=[{"role": "user", "content": task},
                  {"role": "assistant", "content": "已确认的历史事实"},
                  {"role": "assistant", "content": "最新进展"}],
        step=2, tokens_in=100, tokens_out=20,
        recent_actions=["read:a.py"], stop_reason="max_steps",
        summary="已确认的历史事实", summary_until=2,
    )


def test_new_session_has_a_loadable_initial_state(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = store.new_session("检查文件")
    assert re.fullmatch(r"[0-9a-f]{32}", session_id)
    state = store.load(session_id)
    assert state.messages == [{"role": "user", "content": "检查文件"}]
    assert state.session_id == session_id and state.step == 0
    assert store.list_sessions() == [session_id]


def test_roundtrip_preserves_full_state_without_mutating_the_input(tmp_path):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    state = snapshot()
    original = deepcopy(state)
    store.append_step(session_id, state)
    expected = replace(state, session_id=session_id)
    assert asdict(store.load(session_id)) == asdict(expected)
    assert state == original
    state.messages.append({"role": "assistant", "content": "完成"})
    state.step = 3
    state.finished, state.stop_reason = True, "done"
    store.append_step(session_id, state)
    assert store.load(session_id).finished


def test_roundtrip_preserves_tool_pairing_and_reasoning(tmp_path):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    state = snapshot()
    state.messages = [
        {"role": "user", "content": "检查文件"},
        {"role": "assistant", "content": None, "reasoning_content": "保留原始推理",
         "tool_calls": [{"id": "read_1", "type": "function", "function": {
             "name": "read", "arguments": '{"path":"a.py"}',
         }}]},
        {"role": "tool", "tool_call_id": "read_1", "content": "工具执行失败：文件不存在"},
        {"role": "assistant", "content": "需要检查路径"},
    ]
    state.summary_until = 3
    store.append_step(session_id, state)
    assert store.load(session_id).messages == state.messages
    state.summary_until = 2
    with pytest.raises(ValueError, match="摘要"):
        store.append_step(session_id, state)


def test_torn_utf8_tail_is_ignored_and_repaired_before_append(tmp_path):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    state = snapshot()
    store.append_step(session_id, state)
    path = tmp_path / f"{session_id}.jsonl"
    with path.open("ab") as file:
        file.write(b'{"state":"\xe4')
    assert store.load(session_id).step == 2
    store.append_step(session_id, replace(state, step=3))
    assert store.load(session_id).step == 3
    for line in path.read_bytes().splitlines():
        json.loads(line.decode("utf-8"))


def test_corrupt_complete_record_is_rejected_without_repair(tmp_path):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    path = tmp_path / f"{session_id}.jsonl"
    with path.open("ab") as file:
        file.write(b'not-json\n')
    original = path.read_bytes()
    with pytest.raises(ValueError):
        store.load(session_id)
    with pytest.raises(ValueError):
        store.append_step(session_id, snapshot())
    assert path.read_bytes() == original


@pytest.mark.parametrize("session_id", ["", "../outside", "z" * 32, 123])
def test_rejects_invalid_session_ids(tmp_path, session_id):
    with pytest.raises(ValueError):
        SessionStore(tmp_path).load(session_id)


@pytest.mark.parametrize("task", ["", None])
def test_rejects_invalid_initial_task(tmp_path, task):
    with pytest.raises(ValueError):
        SessionStore(tmp_path).new_session(task)


@pytest.mark.parametrize("field,value", [
    ("step", True), ("tokens_in", -1), ("finished", "yes"),
    ("summary_until", 999), ("summary_until", 3), ("summary", ""),
    ("messages", [{"role": "tool", "tool_call_id": "orphan"}]),
])
def test_rejects_invalid_snapshot_before_writing(tmp_path, field, value):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    path = tmp_path / f"{session_id}.jsonl"
    original = path.read_bytes()
    state = snapshot()
    setattr(state, field, value)
    with pytest.raises(ValueError):
        store.append_step(session_id, state)
    assert path.read_bytes() == original


@pytest.mark.parametrize("field,value", [
    ("step", 1), ("tokens_in", 99),
    ("messages", [{"role": "user", "content": "检查文件"}]),
])
def test_rejects_snapshot_regressions(tmp_path, field, value):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    state = snapshot()
    store.append_step(session_id, state)
    with pytest.raises(ValueError):
        store.append_step(session_id, replace(state, **{field: value}))
    assert store.load(session_id).step == 2


def test_lists_only_session_files(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    assert store.list_sessions() == []
    first = store.new_session("first")
    second = store.new_session("second")
    (store.root / "notes.jsonl").write_text("unrelated", encoding="utf-8")
    assert store.list_sessions() == sorted([first, second])


def test_rejects_unsupported_session_version(tmp_path):
    store = SessionStore(tmp_path)
    session_id = store.new_session("检查文件")
    path = tmp_path / f"{session_id}.jsonl"
    header = json.loads(path.read_text(encoding="utf-8"))
    header["version"] = 99
    path.write_text(json.dumps(header) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="版本"):
        store.load(session_id)
