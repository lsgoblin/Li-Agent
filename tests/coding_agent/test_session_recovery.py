"""工具执行前日志、快照清除规则和真实进程锁。"""

from dataclasses import replace
import json
import os
import subprocess
import sys

import pytest

from agent_core.state import AgentState
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def tool_state(session_id):
    return AgentState(
        session_id=session_id, step=1, tokens_in=30, tokens_out=10,
        messages=[
            {"role": "user", "content": "修改文件"},
            {"role": "assistant", "content": None, "reasoning_content": "先修改再核对",
             "tool_calls": [{"id": "edit_1", "type": "function", "function": {
                 "name": "edit", "arguments": '{"path":"a.py"}',
             }}]},
        ],
    )


def test_pending_tools_require_manual_reconciliation(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = store.new_session("修改文件", workspace=tmp_path)
    state = tool_state(session_id)
    store.begin_tools(session_id, state)
    with pytest.raises(UncertainSessionError, match="禁止自动重放"):
        store.load(session_id)
    readonly = store.load(session_id, allow_pending=True)
    assert readonly.stop_reason == "interrupted_tools" and readonly.step == 0
    assert store.pending(session_id)["assistant"] == state.messages[-1]
    assert store.workspace(session_id) == str(tmp_path.resolve())
    with pytest.raises(UncertainSessionError):
        store.append_step(session_id, readonly)
    with pytest.raises(UncertainSessionError):
        store.begin_tools(session_id, state)

    # 只有包含原请求和全部配对结果的快照才能结束 pending。
    state.messages.append({"role": "tool", "tool_call_id": "edit_1", "content": "修改成功"})
    store.append_step(session_id, state)
    assert store.pending(session_id) is None
    assert store.load(session_id).messages == state.messages


def test_an_unrelated_complete_snapshot_cannot_clear_pending(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    store.begin_tools(sid, tool_state(sid))
    unrelated = AgentState(step=1, tokens_in=30, tokens_out=10, messages=[
        {"role": "user", "content": "修改文件"},
        {"role": "assistant", "content": "伪装为已完成"},
    ])
    with pytest.raises(UncertainSessionError):
        store.append_step(sid, unrelated)
    assert store.pending(sid) is not None


def test_partial_pending_record_is_not_an_execution_commit(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    path = tmp_path / f"{sid}.jsonl"
    with path.open("ab") as file:
        file.write(b'{"pending":')
    assert store.load(sid).step == 0
    store.begin_tools(sid, tool_state(sid))
    assert store.pending(sid)["step"] == 1
    assert all(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())


def test_claim_reuses_replay_and_torn_checkpoint_preserves_pending(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    path = tmp_path / f"{sid}.jsonl"
    reads = 0
    original_read = store._read

    def count_replay(session_id):
        nonlocal reads
        reads += 1
        return original_read(session_id)

    monkeypatch.setattr(store, "_read", count_replay)
    state = tool_state(sid)
    with store.claim(sid):
        store.record_request(sid, dict(step=1, model="synthetic", input_estimate=5, input_budget=100,
                                       max_output_tokens=10, max_steps=10, message_count=1))
        store.record_metrics(sid, dict(model="synthetic", purpose="main", elapsed=0, outcome="ok", usage=None))
        store.begin_tools(sid, state)
        assert reads == 1
        with path.open("ab") as file:
            file.write(b'{"base":[1,0],"state":"\xe4')
        with pytest.raises(UncertainSessionError, match="上一批"):
            store.begin_tools(sid, state)
        assert reads == 2
        with pytest.raises(UncertainSessionError, match="禁止自动重放"):
            SessionStore(tmp_path).load(sid)
        state.messages.append({"role": "tool", "tool_call_id": "edit_1", "content": "已确认结果"})
        store.append_step(sid, state)
        assert reads == 2
    assert SessionStore(tmp_path).load(sid) == state


def test_fsync_failure_reloads_complete_checkpoint_from_disk(tmp_path, monkeypatch):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    state = tool_state(sid)

    def fail_fsync(_fd):
        raise OSError("injected fsync failure")

    with store.claim(sid):
        store.begin_tools(sid, state)
        state.messages.append({"role": "tool", "tool_call_id": "edit_1", "content": "已确认结果"})
        with monkeypatch.context() as fault:
            fault.setattr(os, "fsync", fail_fsync)
            with pytest.raises(OSError, match="injected"):
                store.append_step(sid, state)
        store.record_request(sid, dict(step=2, model="synthetic", input_estimate=5, input_budget=100,
                                       max_output_tokens=10, max_steps=10, message_count=3))
    assert store.pending(sid) is None
    assert store.load(sid) == state
    assert store.last_request(sid)["step"] == 2


def test_finished_session_cannot_begin_another_tool_batch(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    done = AgentState(messages=[{"role": "user", "content": "修改文件"},
                                {"role": "assistant", "content": "完成"}],
                      finished=True, stop_reason="done", step=1)
    store.append_step(sid, done)
    with pytest.raises(ValueError, match="已完成"):
        store.begin_tools(sid, replace(done, step=2))


def test_claim_is_exclusive_and_reusable(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    with store.claim(sid):
        with pytest.raises(RuntimeError, match="另一个进程"):
            with store.claim(sid):
                pass
    with store.claim(sid):
        assert store.load(sid).step == 0


def test_process_death_releases_the_os_lock(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    script = (
        "import os,sys\nfrom coding_agent.host.session.store import SessionStore\n"
        "with SessionStore(sys.argv[1]).claim(sys.argv[2]):\n    os._exit(7)\n"
    )
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), sid],
                            capture_output=True, timeout=15)
    assert result.returncode == 7
    with store.claim(sid):
        assert store.load(sid).step == 0


def test_v1_snapshots_are_still_readable_but_cannot_start_tools(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("修改文件")
    path = tmp_path / f"{sid}.jsonl"
    header = json.loads(path.read_text(encoding="utf-8"))
    header["version"] = 1
    path.write_text(json.dumps(header, ensure_ascii=False) + "\n", encoding="utf-8")
    assert store.load(sid).step == 0
    with pytest.raises(ValueError, match="旧版"):
        store.begin_tools(sid, tool_state(sid))
