"""组装编程助手的默认工具集。"""

from dataclasses import replace
from functools import partial

from agent_core.tools import ToolRegistry

from .bash import BASH
from .edit import EDIT
from .read import READ
from .write import WRITE


def build_default_registry(
    workspace_root: str = ".",
    *,
    bash_path: str | None = None,
    bash_fallback_encoding: str | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (READ, EDIT, BASH, WRITE):
        options = {"workspace_root": workspace_root}
        if tool is BASH:
            options.update(shell_path=bash_path, fallback_encoding=bash_fallback_encoding)
        registry.register(replace(tool, execute=partial(tool.execute, **options)))
    return registry
