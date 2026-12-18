"""宿主拥有最终决定权。只传工具名，不把参数、凭据或环境写入审计。"""

import inspect
import logging

from agent_core.tools import ToolResult

from .types import PluginSource

audit = logging.getLogger("coding_agent.plugins")
READ_ONLY = frozenset({"read", "find", "grep", "ls"})


def authorized(descriptor, config, root):
    if descriptor.source is PluginSource.BUILTIN:
        return True
    from ..core.extensions import _trust
    key = f"{descriptor.source.value}:{descriptor.id}"
    grants = config.plugin_grants.get(key)
    allowed = (root == config._bound_root and _trust(root, config)[0] and grants is not None
               and set(descriptor.capabilities).issubset(grants))
    audit.info("plugin=%s authorized=%s", key, allowed)
    return allowed


def permits(config, name):
    from ..builtin.registry import TOOL_GROUPS
    from .discovery import selected
    if name in TOOL_GROUPS and not selected(config, TOOL_GROUPS[name]):
        return False
    return (not config.read_only or name in READ_ONLY) and (
        config.allowed_tools is None or name in config.allowed_tools)


async def check_tool(config, extensions, name):
    from ..core.extensions import can_borrow_extensions
    config.check_workspace_binding()
    if not permits(config, name) or (extensions.active and not can_borrow_extensions(extensions, config)):
        return False
    for runtime in extensions._runtimes():
        for hook in runtime.guards:
            try:
                decision = hook(name)
                if inspect.isawaitable(decision):
                    decision = await decision
                if decision is not True:
                    return False
            except (Exception, SystemExit):
                audit.warning("plugin safety decision failed, denied")
                return False
    config.check_workspace_binding()
    return not extensions.active or can_borrow_extensions(extensions, config)


class ToolScope:
    """每轮独占执行权限。检查轮次只发布声明，退出不改变借入实例的所有权。"""

    def __init__(self, config, extensions, *, activate):
        self.config = config
        self.extensions = extensions
        self._enabled = activate
        self._owners = tuple(r for r in extensions._runtimes() if r.active)

    def close(self):
        self._enabled = False

    def _available(self):
        return self._enabled and all(r.active for r in self._owners)

    def bind(self, execute, name):
        async def invoke(**kwargs):
            if (not self._available() or not await check_tool(self.config, self.extensions, name)
                    or not self._available()):
                return ToolResult(False, "轮次未激活、已结束或安全策略拒绝执行")
            return await execute(**kwargs)
        return invoke
