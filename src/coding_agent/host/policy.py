"""内置功能的启用条件。选择与权限复核都只读配置，不加载工具实现。"""

from copy import deepcopy
from pathlib import Path

from coding_agent.host.config import read_settings
from coding_agent.host.web import WebError
from coding_agent.plugin_runtime.discovery import configured

WEB_TOOLS = ("web_fetch", "web_search", "browser")
WEB_PLUGINS = tuple("builtin." + name for name in WEB_TOOLS)
MCP_ID = "builtin.mcp"
MEMORY_ID = "builtin.memory"
KNOWLEDGE_ID = "builtin.knowledge"
AGENTS_ID = "builtin.agents"
MEMORY_CAPABILITIES = ("tools", "storage", "prompts")


def memory_granted(config):
    config.check_workspace_binding()
    key = "builtin:" + MEMORY_ID
    if key in config.plugin_grants:
        return set(MEMORY_CAPABILITIES).issubset(config.plugin_grants[key] or ())
    try:
        path = Path.home().resolve() / ".coding-agent/settings.json"
        if path.resolve() != path:
            return False
        settings = read_settings(path)
    except (OSError, ValueError, RuntimeError):
        return False
    grants = settings.get("memoryProjects")
    return isinstance(grants, dict) and grants.get(str(config._bound_root)) is True


def mcp_settings(config):
    config.check_workspace_binding()
    if MCP_ID in config.plugin_config:
        value = config.plugin_config[MCP_ID]
    else:
        path = Path.home().resolve() / ".coding-agent/settings.json"
        if path.resolve() != path:
            raise ValueError("MCP 用户设置路径已重定向。")
        projects = read_settings(path).get("mcpProjects", {})
        value = projects.get(str(config._bound_root)) if isinstance(projects, dict) else None
    return value if isinstance(value, dict) else {}


def mcp_enabled(config):
    try:
        return mcp_settings(config).get("enabled") is True
    except (ValueError, OSError, RuntimeError):
        return False


def web_settings(config, plugin):
    # Project files and presets can restrict tool selection, never grant network access.
    config.check_workspace_binding()
    if plugin in config.plugin_config:
        return deepcopy(config.plugin_config[plugin])
    path = Path.home().resolve() / ".coding-agent/settings.json"
    if path.resolve() != path:
        raise WebError("Web 用户设置路径已重定向。")
    projects = read_settings(path).get("webProjects", {})
    if isinstance(projects, dict):
        project = projects.get(str(config._bound_root))
        if isinstance(project, dict) and isinstance(project.get(plugin), dict):
            return project[plugin]
    return {}


def web_enabled(config, plugin):
    try:
        return web_settings(config, plugin).get("enabled") is True
    except (ValueError, OSError, RuntimeError, WebError):
        return False


def selected(config, plugin_id):
    from coding_agent.plugin_runtime.inventory import PACKAGES, DIAGNOSTICS, INTERFACES
    if plugin_id in DIAGNOSTICS or not configured(config, plugin_id):
        return False
    if plugin_id.startswith("builtin.") and plugin_id not in PACKAGES:
        return False
    if plugin_id == AGENTS_ID:
        delegate = INTERFACES.get("delegation@1")
        return bool(delegate in PACKAGES and selected(config, delegate))
    if plugin_id == MCP_ID:
        return plugin_id in PACKAGES and mcp_enabled(config)
    if plugin_id in WEB_PLUGINS:
        return plugin_id in PACKAGES and web_enabled(config, plugin_id)
    item = PACKAGES.get(plugin_id)
    if item and item.manifest.explicit and (
            config.preset_plugins is None and config.enabled_plugins is None):
        return False
    return plugin_id != MEMORY_ID or memory_granted(config)
