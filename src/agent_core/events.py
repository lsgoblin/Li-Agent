"""运行时通知；与模型流事件、持久化回调分别定义。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from copy import deepcopy
from inspect import isawaitable
from uuid import uuid4

from .state import AgentState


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


def event_emitter(state: AgentState, on_event: EventHook | None, *, logger=None):
    """每轮独立编号，读取最新步骤；观察者失败不能中断持久化。"""
    run_id = uuid4().hex
    sequence = 0

    async def emit(kind, **data) -> None:
        nonlocal sequence, on_event
        sequence += 1
        if on_event is None:
            return
        try:
            event = RunEvent(kind, run_id, sequence, state.session_id, state.step, deepcopy(data))
            result = on_event(event)
            if isawaitable(result):
                await result
        except Exception as exc:
            # 显示失败不能打断工具结果配对或磁盘保存；不记录异常正文。
            on_event = None
            if logger is not None:
                logger.warning("运行事件回调已停用：%s", type(exc).__name__)

    return emit
