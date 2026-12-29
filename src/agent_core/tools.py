from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


# 由循环绑定，不允许模型用工具参数指定当前调用的归属。
current_tool_call_id: ContextVar[str] = ContextVar("current_tool_call_id")


class ToolPersistenceError(RuntimeError):
    """工具日志无法确认时中断当前批次，不能按普通工具失败继续。"""


@dataclass
class ToolResult:
    ok: bool
    content: str
    # 结构化附加信息，不喂给模型，用于统计与排障
    meta: dict[str, Any] = field(default_factory=dict)

    images: list[dict[str, Any]] = field(default_factory=list, repr=False)

    def to_message(self) -> str:
        return self.content if self.ok else f"工具执行失败：{self.content}"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[..., Awaitable[ToolResult]] = field(repr=False, default=None)  # type: ignore[assignment]
    supports_updates: bool = False
    # 仅无副作用、无共享可变状态、无需审批的工具可声明。
    parallel_safe: bool = False

    def schema(self) -> dict[str, Any]:
        """OpenAI 兼容的 function schema。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"工具重名：{tool.name}")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise KeyError(f"未知工具：{name}")
        return self._tools[name]

    def __iter__(self):
        return iter(self._tools.values())

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]
