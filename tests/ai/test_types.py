"""模型层事件结构的契约测试，不发起 API 请求。"""

import json
from typing import get_args, get_type_hints

import pytest

from agent_ai.types import StreamEvent, Usage


def test_usage_defaults_to_zero() -> None:
    usage = Usage()
    assert usage.prompt_tokens == 0
    assert usage.completion_tokens == 0


def test_event_kind_separates_reasoning_from_answer() -> None:
    kinds = get_args(get_type_hints(StreamEvent)["kind"])
    assert "reasoning_delta" in kinds
    assert "text_delta" in kinds


def test_tool_calls_preserve_identity_index_and_complete_arguments() -> None:
    calls = [
        StreamEvent(
            kind="tool_call",
            tool_call_id="call_a",
            tool_call_index=0,
            tool_name="read",
            tool_args_raw='{"path": "a.py"}',
        ),
        StreamEvent(
            kind="tool_call",
            tool_call_id="call_b",
            tool_call_index=1,
            tool_name="read",
            tool_args_raw='{"path": "b.py"}',
        ),
    ]

    assert [
        (
            call.tool_call_id,
            call.tool_call_index,
            call.tool_name,
            json.loads(call.tool_args_raw),
        )
        for call in calls
    ] == [
        ("call_a", 0, "read", {"path": "a.py"}),
        ("call_b", 1, "read", {"path": "b.py"}),
    ]


@pytest.mark.parametrize("reason", ["stop", "tool_calls", "length"])
def test_done_preserves_finish_reason(reason: str) -> None:
    event = StreamEvent(kind="done", finish_reason=reason)
    assert event.finish_reason == reason
