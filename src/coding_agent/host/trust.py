"""检查项目授权、插件能力和配置快照。发现和复核授权时均不导入插件代码。"""

from collections.abc import Mapping
import logging
from pathlib import Path

from coding_agent.host.config import Config, project_extension_trust, project_root, read_settings
from coding_agent.plugin_runtime.diagnostics import ExtensionDiagnostic, diagnostic
from coding_agent.plugin_runtime.discovery import configured
from coding_agent.plugin_runtime.types import PluginSource

audit = logging.getLogger("coding_agent.plugins")


def project_trust(root: Path, config: Config) -> tuple[bool, ExtensionDiagnostic | None]:
    path = Path.home().resolve() / ".coding-agent/settings.json"
    try:
        if path.resolve() != path:
            return False, diagnostic("warning", path, "用户信任设置路径已重定向，按未授权处理")
        if project_root(root.resolve()) != root:
            return False, diagnostic("warning", root, "项目根已变化，已拒绝加载")
        settings = read_settings(path)
        if config.isolate_plugins or "isolatedPlugins" in settings:
            return False, None
        override = config.trust_project_extensions
        if override is True and root != config._bound_root:
            override = None
        return project_extension_trust(root, settings, override), None
    except (OSError, RuntimeError, ValueError):
        return False, diagnostic("warning", path, "用户信任设置无法读取，按未授权处理")


def authorized(descriptor, config, root):
    if descriptor.source is PluginSource.BUILTIN:
        return True
    key = f"{descriptor.source.value}:{descriptor.id}"
    grants = config.plugin_grants.get(key)
    allowed = (root == config._bound_root and project_trust(root, config)[0] and grants is not None
               and set(descriptor.capabilities).issubset(grants))
    audit.info("plugin=%s authorized=%s", key, allowed)
    return allowed


def declared_config(descriptor, config):
    values = dict(descriptor.config_defaults)
    if not descriptor.config_keys:
        return values
    for source, layer in config.plugin_settings():
        if not isinstance(layer, dict) or not isinstance(layer.get(descriptor.id, {}), dict):
            raise ValueError(f"{source} [plugin_config.{descriptor.id}] 必须是配置对象")
        settings = layer.get(descriptor.id, {})
        for key in descriptor.config_keys:
            if key in settings:
                descriptor.validate_config(key, settings[key], source)
                values[key] = settings[key]
    return values


def same_config(left, right):
    """配置按类型和值比较，避免 True、1 和 1.0 相互复用。"""
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        return left.keys() == right.keys() and all(same_config(left[k], right[k]) for k in left)
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(same_config(a, b) for a, b in zip(left, right))
    return left == right


def plugin_current(runtime, config, root):
    descriptor = runtime.descriptor
    if not configured(config, descriptor.id) or not authorized(descriptor, config, root):
        return False
    try:
        return same_config(runtime.config_snapshot, declared_config(descriptor, config))
    except (OSError, ValueError, RuntimeError):
        return False
