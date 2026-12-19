"""按原有顺序发布内置插件的工具声明和执行绑定。"""

from agent_core.tools import ToolRegistry

from ...builtin.registry import BUILTINS, TOOL_GROUPS, ToolInfo
from ...plugin_runtime import PluginContext, register_plugins
from ...plugin_runtime.discovery import selected
from ...plugin_runtime.registry import Registration


class BuiltinTools(ToolRegistry):
    def __init__(self):
        super().__init__()
        self.records = {}


def build_default_registry(
    workspace_root: str = ".", *, bash_path: str | None = None, bash_fallback_encoding: str | None = None,
    discovery_tools: bool = False, bash_options=None, skill_catalog=None, config=None, delegation=False,
) -> ToolRegistry:
    from ...builtin import filesystem, memory, search, shell, subagent, todo
    entries = {
        "builtin.filesystem": lambda ctx: filesystem.register(ctx, workspace_root, skill_catalog),
        "builtin.shell": lambda ctx: shell.register(ctx, workspace_root, bash_options, bash_path, bash_fallback_encoding),
    }
    if config is not None:
        entries["builtin.todo"] = lambda ctx: todo.register(ctx, config)
        entries["builtin.memory"] = lambda ctx: memory.register(ctx, config)
    if discovery_tools:
        entries["builtin.search"] = lambda ctx: search.register(ctx, workspace_root)
    if delegation:
        entries["builtin.subagent"] = subagent.register
    registry = BuiltinTools()
    tools = {}

    def context(descriptor):
        def add(tool, *, summary, guidance):
            if tool.name in tools or TOOL_GROUPS.get(tool.name) != descriptor.id:
                raise ValueError(f"内置工具归属冲突：{tool.name}")
            tools[tool.name] = tool
            registry.records[tool.name] = ToolInfo(tool.name, tool.description, descriptor.id, "tools", summary, guidance)
        return PluginContext(descriptor, tools=Registration(add))

    register_plugins(((d, entries[d.id]) for d in BUILTINS if d.id in entries and
                      (config is None or selected(config, d.id))), context_factory=context)
    for name in TOOL_GROUPS:
        if name in tools:
            registry.register(tools[name])
    return registry
