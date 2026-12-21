"""宿主显式内置清单，发现阶段不导入工具实现。"""

from dataclasses import dataclass

from .. import __version__
from ..plugin_runtime.types import API_VERSION, PluginDescriptor, PluginSource

BUILTINS = tuple(
    PluginDescriptor(id="builtin." + name, version=__version__, api_version=API_VERSION,
                     source=PluginSource.BUILTIN, author="Li-Agent", capabilities=tuple(capabilities))
    for name, *capabilities in (
        ("coding", "prompts"), ("filesystem", "tools"), ("shell", "tools"), ("search", "tools"),
        ("todo", "tools", "commands", "storage"), ("plan", "commands", "prompts"),
        ("review", "commands", "prompts"), ("memory", "tools", "storage", "prompts"),
        ("subagent", "tools"), ("skills", "resources"), ("templates", "resources"),
        ("usage_monitor", "commands"),
        ("web_fetch", "tools", "network"), ("web_search", "tools", "network"),
        ("browser", "tools", "network"),
        ("mcp", "tools", "subprocess"),
    )
)


PLUGIN_COMMANDS = {
    "/usage": ("builtin.usage_monitor", "查看会话请求用量和耗时（需启用 builtin.usage_monitor）"),
    "/plan": ("builtin.plan", "查看或切换计划模式：/plan [on|off]"),
    "/todo": ("builtin.todo", "查看当前会话待办"),
    "/review": ("builtin.review", "在新会话审查指定范围：/review [范围]"),
}

TOOL_GROUPS = {
    "read": "builtin.filesystem", "read_image": "builtin.filesystem", "edit": "builtin.filesystem", "bash": "builtin.shell",
    "write": "builtin.filesystem", "grep": "builtin.search", "find": "builtin.search",
    "todo": "builtin.todo", "memory": "builtin.memory",
    "web_fetch": "builtin.web_fetch", "web_search": "builtin.web_search", "browser": "builtin.browser",
    "ls": "builtin.search", "delegate_task": "builtin.subagent",
}


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    source: str
    capability: str
    summary: str
    guidance: str


def discover_resource(config, plugin_id, empty):
    from ..plugin_runtime import PluginContext, register_plugins
    from ..plugin_runtime.discovery import selected
    from ..plugin_runtime.registry import Registration
    from . import skills, templates

    if not selected(config, plugin_id):
        return empty
    entries = {"builtin.skills": skills.register, "builtin.templates": templates.register}
    descriptor = next(item for item in BUILTINS if item.id == plugin_id)
    providers = []
    register_plugins([(descriptor, entries[plugin_id])],
                     context_factory=lambda d: PluginContext(d, resources=Registration(providers.append)))
    provider, = providers
    return provider(config)


def register_prompts(registry, config, tools):
    from functools import partial
    from ..plugin_runtime import PluginContext, register_plugins
    from ..plugin_runtime.registry import Registration
    from . import memory, plan, review
    from ..plugin_runtime.discovery import selected

    entries = {}
    if config.preset == "review" and selected(config, "builtin.review"):
        entries["builtin.review"] = review.register
    if "memory" in tools and selected(config, memory.ID):
        entries[memory.ID] = lambda ctx: memory.prompts(ctx, config)
    if config.plan_mode:
        entries["builtin.plan"] = plan.register
    register_plugins(((d, entries[d.id]) for d in BUILTINS if d.id in entries),
                     context_factory=lambda d: PluginContext(d, prompts=Registration(partial(registry.add, d.id))))
