"""模型层对外提供的流式事件与用量结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class StreamEvent:
    kind: Literal["text_delta", "tool_call", "usage", "done"]
    text: str = ""
    tool_name: str = ""
    tool_args_raw: str = ""
    usage: Usage | None = None
    raw: dict[str, Any] = field(default_factory=dict)
