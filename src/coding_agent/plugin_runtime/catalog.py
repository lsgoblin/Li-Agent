"""Build a checked command and tool index under host-supplied ownership rules."""

from dataclasses import dataclass
from enum import Enum, auto


class CommandAction(Enum):
    """内置命令可以申请的宿主操作。仅有返回值不构成授权。"""

    PLAN_ON = auto()
    PLAN_OFF = auto()
    USE_PRESET = auto()
    READ_SESSION = auto()
    READ_METRICS = auto()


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


def catalog(packages, operations, historical, reserved):
    projects = []
    local = {}
    descriptors = {}
    commands, tools = {}, {}
    for key, candidate in packages.items():
        manifest = candidate.manifest
        if manifest.provides:
            continue
        if key in descriptors or any(key == d.id for d in projects):
            raise ValueError(f"重复插件 ID：{key}")
        if operations.get(key) == "local":
            projects.append(candidate.descriptor)
        else:
            descriptors[key] = candidate.descriptor
        for name in manifest.tools:
            if name in tools or historical.TOOLS.get(name, key) != key:
                raise ValueError(f"内置工具归属冲突：{name}")
            tools[name] = key
        terminal = manifest.terminal
        if terminal and (historical.TERMINAL.get(terminal.name) != key or terminal.before not in reserved):
            raise ValueError(f"终端命令归属冲突或位置无效：{terminal.name}")
        for name, description in manifest.help:
            if (name in commands or name in local or name in reserved
                    or name in historical.TERMINAL or historical.COMMANDS.get(name, key) != key):
                raise ValueError(f"内置命令归属冲突：{name}")
            target = local if operations.get(key) in ("project", "local") else commands
            target[name] = key, description
    return (tuple(_ordered(descriptors, historical.PLUGIN_ORDER).values()),
            _ordered(commands, historical.COMMANDS), _ordered(tools, historical.TOOLS),
            tuple(projects), _ordered(local, historical.COMMANDS))
