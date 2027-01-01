"""应用层插件基础协议。"""

from .installation import verify_bootstrap

verify_bootstrap()

from .api import PluginEntry, register_plugins
from .context import PluginContext
from .types import API_VERSION, PluginDescriptor, PluginSource, parse_descriptors

__all__ = [
    "API_VERSION", "PluginContext", "PluginDescriptor", "PluginEntry", "PluginSource",
    "parse_descriptors", "register_plugins",
]
