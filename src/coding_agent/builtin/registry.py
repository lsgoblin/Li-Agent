"""宿主显式内置清单，发现阶段不导入工具实现。"""

from dataclasses import dataclass
from enum import Enum, auto

from .. import __version__
from ..plugin_runtime.types import API_VERSION, PluginDescriptor, PluginSource
from ..plugin_runtime.official import installed
from . import compatibility
from .terminal_commands import HOST_COMMANDS
from .policy import AGENTS_ID, KNOWLEDGE_ID, MEMORY_ID

BUILTINS = tuple(
    PluginDescriptor(id="builtin." + name, version=__version__, api_version=API_VERSION,
                     source=PluginSource.BUILTIN, author="Li-Agent", capabilities=tuple(capabilities))
    for name, *capabilities in (
        ("coding", "prompts"), ("filesystem", "tools"), ("shell", "tools"), ("search", "tools"),
        ("todo", "tools", "commands", "storage"), ("plan", "commands", "prompts"),
        ("review", "commands", "prompts"), ("memory", "tools", "storage", "prompts", "commands"),
        ("subagent", "tools"), ("skills", "resources"), ("templates", "resources"),
        ("usage_monitor", "commands"),
        ("web_fetch", "tools", "network"), ("web_search", "tools", "network"),
        ("browser", "tools", "network"),
        ("mcp", "tools", "subprocess"),
    )
)

# 既有本地命令增加开关，不向历史会话的模型工具与提示组合追加新成员。
PROJECT_PLUGINS = tuple(
    PluginDescriptor(id=key, version=__version__, api_version=API_VERSION,
                     source=PluginSource.BUILTIN, author="Li-Agent", capabilities=("commands",))
    for key in (KNOWLEDGE_ID, AGENTS_ID)
)

PROJECT_COMMANDS = {
    "/memory": (MEMORY_ID, "查看项目记忆、预览和确认笔记变更"),
    "/knowledge": (KNOWLEDGE_ID, "管理项目文档索引，检索带出处的内容"),
}


class CommandAction(Enum):
    """内置命令可以申请的宿主操作。仅有返回值不构成授权。"""

    PLAN_ON = auto()
    PLAN_OFF = auto()
    REVIEW = auto()
    TODO = auto()
    USAGE = auto()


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


def _ordered(items, historical):
    return {k: items[k] for k in dict.fromkeys((*historical, *items)) if k in items}


def _catalog():
    descriptors = {d.id: d for d in BUILTINS}
    commands, tools = PLUGIN_COMMANDS.copy(), TOOL_GROUPS.copy()
    for key, candidate in PACKAGES.items():
        manifest = candidate.manifest
        if manifest.provides:
            continue
        if key in descriptors or any(key == d.id for d in PROJECT_PLUGINS):
            raise ValueError(f"重复插件 ID：{key}")
        descriptors[key] = candidate.descriptor
        for name in manifest.tools:
            if name in tools or compatibility.TOOLS.get(name, key) != key:
                raise ValueError(f"内置工具归属冲突：{name}")
            tools[name] = key
        for name, description in manifest.help:
            if (name in commands or name in PROJECT_COMMANDS or name in HOST_COMMANDS
                    or compatibility.COMMANDS.get(name, key) != key):
                raise ValueError(f"内置命令归属冲突：{name}")
            commands[name] = key, description
    return (tuple(_ordered(descriptors, compatibility.PLUGIN_ORDER).values()),
            _ordered(commands, compatibility.COMMANDS), _ordered(tools, compatibility.TOOLS))


PACKAGES, DIAGNOSTICS = installed()
BUILTINS, PLUGIN_COMMANDS, TOOL_GROUPS = _catalog()
RESERVED_TOOLS = frozenset((*compatibility.TOOLS, *TOOL_GROUPS))
RESERVED_COMMANDS = frozenset(k[1:] for k in (*HOST_COMMANDS, *compatibility.COMMANDS, *PLUGIN_COMMANDS, *PROJECT_COMMANDS))


def validate_selection(config):
    from .policy import selected
    from ..plugin_runtime.discovery import configured

    known = {d.id for d in (*BUILTINS, *PROJECT_PLUGINS)}
    for key in (*(config.enabled_plugins or ()), *(config.preset_plugins or ())):
        if key.startswith("builtin.") and key not in known and configured(config, key):
            raise ValueError(DIAGNOSTICS.get(key, f"必需插件不可用：{key}"))
    for key, item in PACKAGES.items():
        if item.manifest.provides or not selected(config, key):
            continue
        for dep in item.manifest.requires:
            name, version = dep.split("@")
            if version != "1" or not any(dep in c.manifest.provides for c in PACKAGES.values()):
                raise ValueError(f"服务不可用：{key} → {name}@{version}")
