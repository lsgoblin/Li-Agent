"""按原有顺序发布内置插件的工具声明和执行绑定。"""

from contextlib import AsyncExitStack

from agent_core.tools import ToolRegistry

from coding_agent.host.contributions import register_tools
from coding_agent.host.catalog import TOOL_GROUPS, ToolInfo
from coding_agent.host.permissions import permits


class BuiltinTools(ToolRegistry):
    def __init__(self):
        super().__init__()
        self.records = {}
        self.close_callbacks = []

    async def aclose(self):
        async with AsyncExitStack() as stack:
            for close in self.close_callbacks:
                stack.push_async_callback(close)
            self.close_callbacks.clear()


def build_default_registry(
    workspace_root: str = ".", *, bash_path: str | None = None, bash_fallback_encoding: str | None = None,
    discovery_tools: bool = False, bash_options=None, skill_catalog=None, config=None, delegation=False, scoped=False,
) -> ToolRegistry:
    registry = BuiltinTools()
    tools = {}

    def add(owner, tool, *, summary, guidance):
        if tool.name in tools or TOOL_GROUPS.get(tool.name) != owner:
            raise ValueError(f"内置工具归属冲突：{tool.name}")
        tools[tool.name] = tool, ToolInfo(tool.name, tool.description, owner, "tools", summary, guidance)

    register_tools(
        add, workspace_root, scoped=scoped, bash_path=bash_path, bash_options=bash_options, bash_fallback_encoding=bash_fallback_encoding,
        discovery_tools=discovery_tools, skill_catalog=skill_catalog, config=config,
        delegation=delegation, close_callbacks=registry.close_callbacks,
    )
    names = TOOL_GROUPS
    if config is not None and config.harness.bundles is not None:
        names = tools
    for name in names:
        if name in tools:
            tool, info = tools[name]
            if name == "read_image" and config is None:
                continue
            if config is not None and not permits(config, name):
                continue
            registry.register(tool)
            registry.records[name] = info
    return registry
