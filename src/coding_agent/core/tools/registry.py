"""组装编程助手的默认工具集。"""

from dataclasses import replace
from functools import partial

from agent_core.tools import ToolRegistry

from .bash import BASH
from .edit import EDIT
from .read import READ


def build_default_registry(workspace_root: str = ".",) -> ToolRegistry:


    bound_read = replace(
        READ,
        execute=partial(
            READ.execute,
            workspace_root=workspace_root,
        ),
    )

    bound_edit = replace(
        EDIT,
        execute=partial(
            EDIT.execute,
            workspace_root=workspace_root,
        ),
    )

    bound_bash = replace(
        BASH,
        execute=partial(
            BASH.execute,
            workspace_root=workspace_root,
        ),
    )


    registry = ToolRegistry()
    for tool in (bound_read, bound_edit, bound_bash):
        registry.register(tool)
    return registry
