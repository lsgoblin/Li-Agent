"""组装编程助手的默认工具集。"""

from dataclasses import replace
from functools import partial

from agent_core.tools import ToolRegistry

from .bash import BASH
from .edit import EDIT
from .read import READ
from .write import WRITE


def build_default_registry(workspace_root: str = ".",) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (READ, EDIT, BASH, WRITE):
        registry.register(replace(tool, execute=partial(tool.execute, workspace_root=workspace_root)))
    return registry
