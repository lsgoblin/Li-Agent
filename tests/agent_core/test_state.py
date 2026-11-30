"""通用运行状态的行为测试，不依赖编程应用。"""

from agent_core.state import AgentState


def test_record_action_detects_no_progress() -> None:
    state = AgentState()
    assert state.record_action("read:src/a.py", limit=3) is False
    assert state.record_action("read:src/a.py", limit=3) is False
    assert state.record_action("read:src/a.py", limit=3) is True


def test_record_action_allows_varied_work() -> None:
    state = AgentState()
    for sig in ("read:a", "edit:a", "bash:pytest"):
        assert state.record_action(sig, limit=3) is False


def test_record_action_matches_legacy_signatures_without_rewriting_them() -> None:
    signature = 'error:' + 'synthetic tool output' * 200
    state = AgentState(recent_actions=[signature])
    assert state.record_action(signature, limit=3) is False
    assert state.record_action(signature, limit=3) is True
    assert state.recent_actions[0] == signature
    assert len(state.recent_actions[1]) == 71
    assert state.recent_actions[1] == state.recent_actions[2]
