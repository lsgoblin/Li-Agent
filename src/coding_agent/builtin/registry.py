"""宿主显式内置清单，发现阶段不导入工具实现。"""

from dataclasses import dataclass
from enum import Enum, auto

from .. import __version__
from ..plugin_runtime.types import API_VERSION, PluginDescriptor, PluginSource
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
