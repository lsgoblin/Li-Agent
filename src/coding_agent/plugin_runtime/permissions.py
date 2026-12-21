"""宿主拥有最终决定权。只传工具名，不把参数、凭据或环境写入审计。"""

import logging
from copy import deepcopy

from agent_core.tools import ToolResult

from .types import PluginSource
from .hooks import decide, filter_result, invoke

audit = logging.getLogger("coding_agent.plugins")
READ_ONLY = frozenset({"read", "read_image", "find", "grep", "ls"})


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
    if name.startswith("mcp__") and (config.effective_permissions not in ("default", "full-access")
                                    or not selected(config, "builtin.mcp")):
        return False
    if name == "read_image" and not config.image_input_supported:
        return False
    if name in TOOL_GROUPS and not selected(config, TOOL_GROUPS[name]):
        return False
    return (config.effective_permissions != "read-only" or name in READ_ONLY) and (
        config.allowed_tools is None or name in config.allowed_tools)


async def check_tool(config, extensions, name, arguments=None):
    from ..core.extensions import can_borrow_extensions
    config.check_workspace_binding()
    if not permits(config, name) or (extensions.active and not can_borrow_extensions(extensions, config)):
        return False
    for runtime in extensions._runtimes():
        for hook in runtime.guards:
            try:
                if await invoke(hook, name) is not True:
                    return False
            except (Exception, SystemExit):
                audit.warning("plugin safety decision failed, denied")
                return False
    if not await decide(extensions, "before_tool_call", tool_name=name, arguments=arguments or {}):
        return False
    config.check_workspace_binding()
    return not extensions.active or can_borrow_extensions(extensions, config)


class ToolScope:
    """每轮独占执行权限。检查轮次只发布声明，退出不改变借入实例的所有权。"""

    def __init__(self, config, extensions, *, activate):
        self.config = config
        self.extensions = extensions
        self._enabled = activate
        self._bindings = {}
        self._owners = tuple(r for r in extensions._runtimes() if r.active)

    def close(self):
        self._enabled = False
        self._bindings.clear()

    def _available(self):
        return self._enabled and all(r.active for r in self._owners)

    async def prepare(self, bound, arguments):
        """在 tool_start 前决策，通知后仍由宿主检查当前授权。"""
        from ..core.extensions import can_borrow_extensions
        if not self._available() or bound not in self._bindings:
            return None
        name, execute = self._bindings[bound]
        arguments = deepcopy(arguments)
        if not await check_tool(self.config, self.extensions, name, arguments):
            return None

        def still_allowed():
            return (self._available() and permits(self.config, name)
                    and (not self.extensions.active or can_borrow_extensions(self.extensions, self.config)))

        async def checked(*, on_update=None):
            self.config.check_workspace_binding()
            if not still_allowed():
                return ToolResult(False, "轮次已结束或授权已失效")
            updates = {"on_update": on_update} if on_update is not None else {}
            result = await execute(**arguments, **updates)
            if not still_allowed():
                return ToolResult(result.ok, "轮次已结束或授权已失效", result.meta)
            if result.images and name != "read_image" and not (
                name == "browser" and arguments.get("action") == "screenshot" and self.config.image_input_supported
            ):
                return ToolResult(False, "该工具无权返回图片。")
            return await filter_result(self.extensions, name, result)

        return checked

    def bind(self, execute, name):
        async def bound(**kwargs):
            update = kwargs.pop("on_update", None)
            checked = await self.prepare(bound, kwargs)
            if checked is None:
                return ToolResult(False, "轮次未激活、已结束或安全策略拒绝执行")
            return await checked(on_update=update)
        self._bindings[bound] = name, execute
        return bound
