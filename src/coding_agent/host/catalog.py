"""宿主显式内置清单，发现阶段不导入工具实现。"""

from coding_agent.host import compatibility
from coding_agent.host.terminal_commands import HOST_COMMANDS
from coding_agent.plugin_runtime.catalog import CommandAction as CommandAction
from coding_agent.plugin_runtime.catalog import ToolInfo as ToolInfo
from coding_agent.plugin_runtime.catalog import catalog
from coding_agent.plugin_runtime.inventory import (
    DIAGNOSTICS,
    INTERFACES,
    OPERATIONS,
    PACKAGES,
)

BUILTINS, PLUGIN_COMMANDS, TOOL_GROUPS, PROJECT_PLUGINS, PROJECT_COMMANDS = catalog(
    PACKAGES, OPERATIONS, compatibility, HOST_COMMANDS,
)
RESERVED_TOOLS = frozenset((*compatibility.TOOLS, *TOOL_GROUPS))
TERMINAL_COMMANDS = {item.manifest.terminal.name: (owner, item.manifest.terminal)
                     for owner, item in PACKAGES.items() if item.manifest.terminal}
RESERVED_COMMANDS = frozenset(k[1:] for k in (
    *HOST_COMMANDS, *compatibility.COMMANDS, *compatibility.TERMINAL, *PLUGIN_COMMANDS, *PROJECT_COMMANDS,
))


def ordered(config):
    """Mount order is explicit for bundles. Legacy profiles retain historical order."""
    profile = getattr(config, "harness", None)
    if not profile or profile.bundles is None:
        return BUILTINS
    items = {d.id: d for d in BUILTINS}
    return tuple(items[m.plugin_id] for m in profile.mounts if m.plugin_id in items)


def validate_selection(config):
    from coding_agent.host.policy import selected
    from coding_agent.plugin_runtime.discovery import configured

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
