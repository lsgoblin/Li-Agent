"""工具层基类与注册表。

一个工具 = 一份 JSON Schema + 一个执行函数 + 统一的返回结构。

错误信息必须可读、可行动：`文件不存在：src/main.py` 比 `Error: ENOENT` 强得多，
模型是靠这句话决定下一步的。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


@dataclass
class ToolResult:
    ok: bool
    content: str
    # 结构化附加信息，不喂给模型，用于统计与排障
    meta: dict[str, Any] = field(default_factory=dict)

    def to_message(self) -> str:
        return self.content if self.ok else f"工具执行失败：{self.content}"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[..., Awaitable[ToolResult]] = field(repr=False, default=None)  # type: ignore[assignment]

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

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]


def build_default_registry() -> ToolRegistry:
    """默认工具集。先三个，评测暴露问题再加 glob / grep。"""
    from .bash import BASH
    from .edit import EDIT
    from .read import READ

    registry = ToolRegistry()
    for tool in (READ, EDIT, BASH):
        registry.register(tool)
    return registry
