"""跨版本会话样本。内容全部为合成数据，不执行样本中的命令，不访问服务商。

v1 由 5b37dd6 的 SessionStore 与 AgentState 写出。v2 来自 b3c82ef 的
begin_tools、append_step、choose_approval、finish_approval。使用固定会话 ID、
POSIX 根路径、合成执行绑定及结果，避免以后用新版编解码器生成自己的期望值。
"""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path

import pytest

from agent_core.state import AgentState
from coding_agent.host.session import session_log
from coding_agent.host.session.approval import approval_request
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def _sample(name):
    raw = (Path(__file__).parent / "fixtures" / "session" / f"{name}.jsonl").read_bytes()
    lines = raw.replace(b"\r\n", b"\n").splitlines(keepends=True)
    return json.loads(lines[0])["session_id"], lines


@pytest.fixture(params=[SessionStore, MemorySessionStore])
def store(request, tmp_path):
    return request.param(tmp_path / "sessions")


def test_v1_legacy_defaults_and_full_checkpoint(store):
    sid, lines = _sample("v1")
    store._publish(sid, b"".join(lines))
    state = store.load(sid)
    assert state.finished and state.messages[-1]["content"] == "完成"
    assert (state.step, state.tokens_in, state.tokens_out) == (1, 9, 3)
    assert (state.turn_start_step, state.context_error, state.prompt_sample) == (0, "", None)
    assert (state.summary_stage, state.summary_pending_until, state.summary_missing_usage) == ("", 0, 0)
    with store.claim(sid):
        store.append_step(sid, state.next_turn("继续"))
        with pytest.raises(ValueError, match="旧版会话"):
            store.begin_tools(sid, state)
    with store._open_log(sid) as stream:
        appended = json.loads(stream.readlines()[-1])
    assert set(appended) == {"state"}
    assert appended["state"]["messages"] == [*state.messages, {"role": "user", "content": "继续"}]
    assert store.load(sid).turn_start_step == 1


@pytest.mark.parametrize("name", ["v2-bash", "v2-mcp"])
def test_v2_pending_and_delta_round_trip(store, name):
    sid, lines = _sample(name)
    # 前两行含执行前记录。截断的下一行不能清除未决状态。
    prefix = b"".join(lines[:2])
    snapshot = session_log.parse(sid, prefix + lines[2][:-4])
    assert snapshot.valid_end == len(prefix)
    with pytest.raises(UncertainSessionError):
        snapshot.load()
    assert snapshot.load(allow_pending=True).stop_reason == "interrupted_tools"
    store._publish(sid, prefix)
    with pytest.raises(UncertainSessionError):
        store.load(sid)
    paused = session_log.parse(sid, prefix + lines[2]).load()
    assert (paused.step, paused.tokens_in, paused.tokens_out) == (1, 25, 5)
    assert paused.stop_reason == "requires_approval"
    with store.claim(sid):
        store.append_step(sid, paused)
    with store._open_log(sid) as stream:
        assert stream.read() == prefix + lines[2]
    assert store.load(sid) == paused


@pytest.mark.parametrize("committed", [1, 2])
def test_append_discards_only_the_incomplete_tail(store, committed):
    sid, lines = _sample("v2-bash")
    prefix = b"".join(lines[:committed])
    store._publish(sid, prefix + lines[committed][:14])
    store.set_name(sid, "renamed")
    snapshot = store.snapshot(sid)
    assert snapshot.header["name"] == "renamed"
    with store._open_log(sid) as stream:
        assert stream.read() == prefix + b'{"name": "renamed"}\n'
    if committed == 2:
        with pytest.raises(UncertainSessionError):
            snapshot.load()
    else:
        assert snapshot.load().step == 0


@pytest.mark.skipif(os.name != "posix", reason="旧审批标识包含 POSIX 绝对路径")
@pytest.mark.parametrize("name", ["v2-bash", "v2-mcp"])
def test_v2_bound_approval_and_interrupted_delivery(store, name):
    sid, lines = _sample(name)
    choice = json.loads(lines[3])["approval_choice"]
    store._publish(sid, b"".join(lines[:3]))
    request = store.approval(sid, choice["shell"], execution_binding=choice.get("execution_binding"),
                             check_policy=False)
    assert request["token"] == choice["token"]
    approved = session_log.parse(sid, b"".join(lines[:4]))
    assert approved.pending["approval_token"] == choice["token"]
    with pytest.raises(UncertainSessionError):
        approved.load()
    completed = session_log.parse(sid, b"".join(lines))
    assert completed.load().messages[-1]["content"] == "示例结果"
    assert completed.header["mcp_calls"] == ({"demo": 1} if name == "v2-mcp" else {})
    tampered = b"".join(lines).replace(b'"tokens_in": 25', b'"tokens_in": 26')
    with pytest.raises(ValueError, match="审批请求已变化"):
        session_log.parse(sid, tampered)
    with pytest.raises(ValueError, match="审批执行结果不匹配"):
        session_log.parse(sid, b"".join(lines + lines[-1:]))


@pytest.mark.skipif(os.name != "posix", reason="旧审批标识包含 POSIX 绝对路径")
@pytest.mark.parametrize("name", ["v2-bash", "v2-mcp"])
def test_runtime_only_fields_do_not_change_approval_or_checkpoint(name):
    @dataclass
    class ExtendedState(AgentState):
        runtime_handle: object = field(default_factory=object)

    sid, lines = _sample(name)
    state = session_log.parse(sid, b"".join(lines[:3])).load()
    extended = ExtendedState(**vars(state))
    assert session_log.snapshot_fields(extended) == vars(state)
    previous = session_log.parse(sid, b"".join(lines[:2]))
    assert session_log.encode([session_log.checkpoint(sid, previous, extended)]) == lines[2]
    choice = json.loads(lines[3])["approval_choice"]
    bound = approval_request(extended, choice["workspace"], choice["shell"], check_policy=False,
                             execution_binding=choice.get("execution_binding"))
    assert bound["token"] == choice["token"]


@pytest.mark.parametrize(("source", "old", "new", "reason"), [
    ("v1", b'"version": 1', b'"version": 9', "版本"),
    ("v1", b'"step": 1', b'"step": true', "状态字段"),
    ("v1", b'"step": 1', b'"step": 1, "unknown": null', "快照字段"),
    ("v2-bash", b'"base": [1, 0]', b'"base": [0, 0]', "增量快照"),
    ("v2-mcp", b'"tokens_out": 5, "stop_reason"', b'"tokens_out": 4, "stop_reason"', "待完成工具请求"),
])
def test_replay_rejects_corrupt_records(source, old, new, reason):
    sid, lines = _sample(source)
    with pytest.raises((ValueError, UncertainSessionError), match=reason):
        session_log.parse(sid, b"".join(lines).replace(old, new))
