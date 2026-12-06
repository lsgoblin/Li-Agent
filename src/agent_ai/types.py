"""模型层对外提供的流式事件与用量结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None

    @property
    def uncached_tokens(self) -> int | None:
        if self.cache_read_tokens is None or self.cache_write_tokens is None:
            return None
        value = self.prompt_tokens - self.cache_read_tokens - self.cache_write_tokens
        return value if value >= 0 else None


@dataclass
class StreamEvent:
    """单次模型响应的事件；tool_call 携带完整调用。"""

    kind: Literal[
        "text_delta", "reasoning_delta", "tool_call", "usage", "done"
    ]
    text: str = ""
    tool_call_id: str = ""
    tool_call_index: int | None = None
    tool_name: str = ""
    tool_args_raw: str = ""
    usage: Usage | None = None
    finish_reason: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
