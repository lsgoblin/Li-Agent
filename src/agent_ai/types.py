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


def tool_call_error(finish_reason: str, calls: list[StreamEvent]) -> str | None:
    if finish_reason == "tool_calls":
        if not calls:
            return "结束原因为 tool_calls，但没有工具调用。"

        seen_ids: set[str] = set()
        for call in calls:
            if not call.tool_call_id or not call.tool_name:
                return "工具调用缺少 id 或函数名。"
            if call.tool_call_id in seen_ids:
                return "多个工具调用使用了相同的 id。"
            seen_ids.add(call.tool_call_id)
    elif calls and finish_reason == "stop":
        return "工具调用与结束原因 stop 不一致。"
    return None


@dataclass
class StreamResponse:
    """单次流的协议状态。摘要只接受正文和一次用量，任务可以请求工具。"""

    summary: bool = False
    text: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    calls: list[StreamEvent] = field(default_factory=list)
    usage: Usage | None = None
    finish_reason: str | None = None
    done: bool = False
    invalid: bool = False

    def accept(self, event: StreamEvent) -> bool:
        """返回该事件是否可交给显示或计量回调。结束帧后的数据一律忽略。"""
        if self.done:
            self.invalid = True
            return False
        if event.kind == "text_delta":
            self.text.append(event.text)
        elif event.kind == "reasoning_delta":
            if not self.summary:
                self.reasoning.append(event.text)
        elif event.kind == "tool_call" and not self.summary:
            self.calls.append(event)
        elif event.kind == "usage" and event.usage is not None:
            duplicate = self.summary and self.usage is not None
            self.usage = event.usage
            if duplicate:
                self.invalid = True
                return False
        elif event.kind == "done":
            self.done = True
            self.finish_reason = event.finish_reason
        else:
            self.invalid = True
            return False
        return True

    def error(self) -> str:
        if self.invalid or not self.done or self.finish_reason is None:
            return "invalid_response"
        if not self.summary and tool_call_error(self.finish_reason, self.calls):
            return "invalid_response"
        if self.finish_reason == "stop" or (not self.summary and self.finish_reason == "tool_calls"):
            return ""
        return f"model_{self.finish_reason}"

    def assistant_message(self) -> dict[str, Any]:
        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(self.text) or None,
            "reasoning_content": "".join(self.reasoning),
        }
        if self.calls:
            message["tool_calls"] = [
                {
                    "id": call.tool_call_id,
                    **{key: call.raw[key] for key in ("gemini", "responses") if key in call.raw},
                    "type": "function",
                    "function": {"name": call.tool_name, "arguments": call.tool_args_raw},
                }
                for call in self.calls
            ]
        return message
