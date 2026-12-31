"""宿主显式内置清单，发现阶段不导入工具实现。"""

from dataclasses import dataclass
from enum import Enum, auto

from .inventory import PACKAGES, DIAGNOSTICS, OPERATIONS, INTERFACES
from . import compatibility
from .terminal_commands import HOST_COMMANDS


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


def _catalog():
    projects = []
    local = {}
    descriptors = {}
    commands, tools = {}, {}
    for key, candidate in PACKAGES.items():
        manifest = candidate.manifest
        if manifest.provides:
            continue
        if key in descriptors or any(key == d.id for d in projects):
            raise ValueError(f"重复插件 ID：{key}")
        if OPERATIONS.get(key) == "local":
            projects.append(candidate.descriptor)
        else:
            descriptors[key] = candidate.descriptor
        for name in manifest.tools:
            if name in tools or compatibility.TOOLS.get(name, key) != key:
                raise ValueError(f"内置工具归属冲突：{name}")
            tools[name] = key
        for name, description in manifest.help:
            if (name in commands or name in local or name in HOST_COMMANDS
                    or compatibility.COMMANDS.get(name, key) != key):
                raise ValueError(f"内置命令归属冲突：{name}")
            target = local if OPERATIONS.get(key) in ("project", "local") else commands
            target[name] = key, description
    return (tuple(_ordered(descriptors, compatibility.PLUGIN_ORDER).values()),
            _ordered(commands, compatibility.COMMANDS), _ordered(tools, compatibility.TOOLS),
            tuple(projects), _ordered(local, compatibility.COMMANDS))


BUILTINS, PLUGIN_COMMANDS, TOOL_GROUPS, PROJECT_PLUGINS, PROJECT_COMMANDS = _catalog()
RESERVED_TOOLS = frozenset((*compatibility.TOOLS, *TOOL_GROUPS))
RESERVED_COMMANDS = frozenset(k[1:] for k in (*HOST_COMMANDS, *compatibility.COMMANDS, *PLUGIN_COMMANDS, *PROJECT_COMMANDS))


def ordered(config):
    """Mount order is explicit for bundles. Legacy profiles retain historical order."""
    profile = getattr(config, "harness", None)
    if not profile or profile.bundles is None:
        return BUILTINS
    items = {d.id: d for d in BUILTINS}
    return tuple(items[m.plugin_id] for m in profile.mounts if m.plugin_id in items)


def validate_selection(config):
    from .policy import selected
    from ..plugin_runtime.discovery import configured

    config.harness.check_mounts(PACKAGES)
    known = {d.id for d in (*BUILTINS, *PROJECT_PLUGINS)}
    for key in (*(config.enabled_plugins or ()), *(config.preset_plugins or ())):
        if key.startswith("builtin.") and key not in known and configured(config, key):
            raise ValueError(DIAGNOSTICS.get(key, f"必需插件不可用：{key}"))
    for key, item in PACKAGES.items():
        if item.manifest.provides or not selected(config, key):
            continue
        for dep in item.manifest.requires:
            if dep in INTERFACES and selected(config, INTERFACES[dep]):
                continue
            name, version = dep.split("@")
            if version != "1" or not any(
                    dep in c.manifest.provides and config.harness.includes(k) and k not in config.disabled_plugins
                    for k, c in PACKAGES.items()):
                raise ValueError(f"服务不可用：{key} → {name}@{version}")
