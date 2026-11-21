"""组装编程助手的默认工具集。"""

from dataclasses import replace
from functools import partial

from agent_core.tools import ToolRegistry

from .bash import BASH, create_bash_tool
from .discovery import FIND, GREP, LS
from .edit import EDIT
from .read import READ
from .write import WRITE


def build_default_registry(
    workspace_root: str = ".",
    *,
    bash_path: str | None = None,
    bash_fallback_encoding: str | None = None,
    discovery_tools: bool = False,
    bash_options=None,
    skill_catalog=None,
) -> ToolRegistry:
    registry = ToolRegistry()
    selected = (READ, EDIT, BASH, WRITE)
    if discovery_tools:
        selected += (GREP, FIND, LS)
    for tool in selected:
        options = {"workspace_root": workspace_root}
        if tool is READ and skill_catalog is not None:
            options["skill_catalog"] = skill_catalog
        if tool is BASH:
            registry.register(create_bash_tool(workspace_root, options=bash_options, shell_path=bash_path,
                                               fallback_encoding=bash_fallback_encoding))
            continue
        registry.register(replace(tool, execute=partial(tool.execute, **options)))
    return registry
