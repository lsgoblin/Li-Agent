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
