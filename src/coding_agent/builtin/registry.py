"""宿主显式内置清单，发现阶段不导入工具实现。"""

from dataclasses import dataclass

from .. import __version__
from ..plugin_runtime.types import API_VERSION, PluginDescriptor, PluginSource

BUILTINS = tuple(
    PluginDescriptor(id="builtin." + name, version=__version__, api_version=API_VERSION,
                     source=PluginSource.BUILTIN, author="Li-Agent", capabilities=(capability,))
    for name, capability in (
        ("coding", "prompts"), ("filesystem", "tools"), ("shell", "tools"), ("search", "tools"),
        ("subagent", "tools"), ("skills", "resources"), ("templates", "resources"),
    )
)



TOOL_GROUPS = {
    "read": "builtin.filesystem", "edit": "builtin.filesystem", "bash": "builtin.shell",
    "write": "builtin.filesystem", "grep": "builtin.search", "find": "builtin.search",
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
