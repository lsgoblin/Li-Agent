"""组装编程助手的默认工具集。"""

from agent_core.tools import ToolRegistry

from .bash import BASH
from .edit import EDIT
from .read import READ


def build_default_registry() -> ToolRegistry:
    """先三个工具，评测暴露问题再加 glob / grep。"""
    registry = ToolRegistry()
    for tool in (READ, EDIT, BASH):
        registry.register(tool)
    return registry
