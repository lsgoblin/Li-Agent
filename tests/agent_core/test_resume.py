"""恢复边界在模型请求前校验，不构造模型响应。"""

from copy import deepcopy
from functools import partial

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry


def stream():
    return partial(stream_chat, api_key="unused", base_url="http://127.0.0.1:1")


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools"])
async def test_resume_does_not_bypass_a_deliberate_or_uncertain_stop(reason):
    state = AgentState(messages=[{"role": "user", "content": "task"}], stop_reason=reason)
    with pytest.raises(ValueError, match="禁止自动恢复"):
        await run("task", stream=stream(), tools=ToolRegistry(), initial_state=state)
    assert state.stop_reason == reason


async def test_total_step_limit_does_not_reset_on_resume():
    initial = AgentState(messages=[{"role": "user", "content": "task"}],
                         step=3, tokens_in=100, tokens_out=20, stop_reason="max_steps")
    original = deepcopy(initial)
    saved = []
    state = await run("task", stream=stream(), tools=ToolRegistry(), initial_state=initial,
                      max_steps=3, on_checkpoint=lambda s: saved.append(deepcopy(s)))
    assert state.step == 3 and state.stop_reason == "max_steps"
    assert (state.tokens_in, state.tokens_out) == (100, 20)
    assert initial == original and saved[-1] == state


async def test_completed_state_is_returned_without_request_or_checkpoint():
    initial = AgentState(messages=[{"role": "user", "content": "task"},
                                    {"role": "assistant", "content": "done"}],
                         step=2, finished=True, stop_reason="done")
    saved = []
    state = await run("task", stream=stream(), tools=ToolRegistry(), initial_state=initial,
                      on_checkpoint=lambda s: saved.append(s))
    assert state == initial and state is not initial
    assert saved == []


async def test_restored_task_must_match():
    initial = AgentState(messages=[{"role": "user", "content": "old"}])
    with pytest.raises(ValueError, match="不一致"):
        await run("new", stream=stream(), tools=ToolRegistry(), initial_state=initial)


async def test_pre_request_checkpoint_failure_propagates_and_is_not_retried():
    attempts = []
    def checkpoint(state):
        attempts.append(state.step)
        raise OSError("disk full")
    with pytest.raises(OSError, match="disk full"):
        await run("task", stream=stream(), tools=ToolRegistry(), on_checkpoint=checkpoint)
    assert attempts == [0]


@pytest.mark.parametrize("field,value", [
    ("step", True), ("tokens_in", -1), ("tokens_out", False),
    ("messages", None), ("finished", True),
])
async def test_invalid_restored_state_is_rejected_before_request(field, value):
    initial = AgentState(messages=[{"role": "user", "content": "task"}])
    setattr(initial, field, value)
    with pytest.raises(ValueError):
        await run("task", stream=stream(), tools=ToolRegistry(), initial_state=initial)
