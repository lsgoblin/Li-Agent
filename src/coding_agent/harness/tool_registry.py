"""按原有顺序发布内置插件的工具声明和执行绑定。"""

from agent_core.tools import ToolRegistry

from ..builtin.contributions import tool_entries
from ..builtin.policy import selected
from ..builtin.registry import BUILTINS, TOOL_GROUPS, ToolInfo
from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.registry import Registration
from ..plugin_runtime.permissions import permits


class BuiltinTools(ToolRegistry):
    def __init__(self):
        super().__init__()
        self.records = {}
        self.close_callbacks = []

    async def aclose(self):
        while self.close_callbacks:
            await self.close_callbacks.pop()()


def build_default_registry(
    workspace_root: str = ".", *, bash_path: str | None = None, bash_fallback_encoding: str | None = None,
    discovery_tools: bool = False, bash_options=None, skill_catalog=None, config=None, delegation=False, scoped=False,
) -> ToolRegistry:
    registry = BuiltinTools()
    entries = tool_entries(
        workspace_root, bash_path=bash_path, bash_options=bash_options, bash_fallback_encoding=bash_fallback_encoding,
        discovery_tools=discovery_tools, skill_catalog=skill_catalog, config=config,
        delegation=delegation, close_callbacks=registry.close_callbacks,
    )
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
    for name, owner in TOOL_GROUPS.items():
        if name in tools:
            tool = tools[name]
            if name == "read_image" and config is None:
                continue
            if config is not None and not permits(config, name):
                continue
            mode = config.effective_permissions if config else "default"
            if owner == "builtin.shell":
                from ..core.export import known_keys
                tool.execute = _bind(tool, _output_keys=known_keys(config), permissions=mode, project_only=scoped,
                                     approval_policy=config.approval_policy if config else "ask")
            elif owner in {"builtin.filesystem", "builtin.search"}:
                tool.execute = _bind(tool, full_access=mode == "full-access" and not scoped)
            registry.register(tool)
    return registry


def _bind(tool, **policy):
    """Only schema arguments may cross the model/host boundary."""
    from agent_core.tools import ToolResult
    execute = tool.execute
    allowed = set(tool.parameters["properties"])

    if tool.supports_updates:
        allowed.add("on_update")

    async def checked(*args, **kwargs):
        if kwargs.keys() - allowed:
            return ToolResult(False, "工具参数包含未授权字段。")
        return await execute(*args, **kwargs, **policy)

    return checked
