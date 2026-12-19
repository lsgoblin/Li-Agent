"""运行时通知；与模型流事件、持久化回调分别定义。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class RunEvent:
    kind: Literal[
        "run_start", "turn_start", "text_delta", "reasoning_delta",
        "message_end", "tool_start", "tool_update", "tool_end", "turn_end", "error", "run_end",
        "retry_wait", "retry_end",
        "session_start", "session_end", "agent_start", "agent_end", "agent_error",
        "after_model_response", "after_compaction",
    ]
    run_id: str
    sequence: int
    session_id: str
    step: int
    data: dict[str, Any] = field(default_factory=dict)


EventHook = Callable[[RunEvent], None | Awaitable[None]]
