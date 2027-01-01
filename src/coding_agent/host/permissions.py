"""宿主拥有最终决定权。只传工具名，不把参数、凭据或环境写入审计。"""

from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import replace
from inspect import isawaitable

from coding_agent.host.disk import run_disk

from agent_core.tools import ToolResult

from coding_agent.host.trust import audit, authorized as authorized
from coding_agent.plugin_runtime.hooks import decide, filter_result, invoke

READ_ONLY = frozenset({"read", "read_image", "find", "grep", "ls"})


def permits(config, name):
    from coding_agent.host.policy import selected
    from coding_agent.host.catalog import TOOL_GROUPS, RESERVED_TOOLS
    if config.execution_stopped():
        return False
    if config._delegated_tools is not None and name not in config._delegated_tools:
        return False
    if name.startswith("mcp__") and (config.effective_permissions not in ("default", "full-access")
                                    or not selected(config, "builtin.mcp")):
        return False
    if name == "read_image" and not config.image_input_supported:
        return False
    if name in RESERVED_TOOLS and (name not in TOOL_GROUPS or not selected(config, TOOL_GROUPS[name])):
        return False
    return (config.effective_permissions != "read-only" or name in READ_ONLY) and (
        config.allowed_tools is None or name in config.allowed_tools)


def source_current(name):
    from coding_agent.host.catalog import TOOL_GROUPS, PACKAGES
    owner = "builtin.mcp" if name.startswith("mcp__") else TOOL_GROUPS.get(name)
    item = PACKAGES.get(owner)
    if item:
        try:
            item.check()
        except (OSError, ValueError, RuntimeError):
            return False
    return True


async def check_tool(config, extensions, name, arguments=None):
    from coding_agent.host.extensions import can_borrow_extensions, sources_current
    config.check_workspace_binding()
    if not await run_disk(source_current, name):
        return False
    if not permits(config, name) or (extensions.active and not can_borrow_extensions(extensions, config)):
        return False
    if not await run_disk(sources_current, extensions):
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
    return permits(config, name) and (not extensions.active or can_borrow_extensions(extensions, config))


class ToolScope:
    """每轮独占执行权限。检查轮次只发布声明，退出不改变借入实例的所有权。"""

    def __init__(self, config, extensions, *, activate):
        self.config = config
        self.extensions = extensions
        self.security = None
        self._claim = None
        self._enabled = activate
        self._bindings = {}
        self._owners = tuple(r for r in extensions._runtimes() if r.active)

    async def _record(self, name, phase, request=None):
        if self.security:
            return await self.security.record("tool", name, phase, request)

    def close(self):
        self._enabled = False
        self._bindings.clear()

    def _available(self):
        return (self._enabled and (self.security is None or self._claim())
                and all(r.active for r in self._owners))

    def bind_session(self, security):
        """预览、已释放或已绑定的轮次不能领取新的会话执行权限。"""
        if not self._available() or self.security is not None or security.config is not self.config:
            raise PermissionError("当前轮次不能绑定会话")
        from coding_agent.host.session.session_scope import claim_active, current_session
        try:
            root, session, _ = current_session()
        except PermissionError:
            # Callers may inspect a detached table, but cannot execute it.
            self._claim = lambda: False
        else:
            if (root, session) != (security.store.root, security.session):
                raise PermissionError("当前轮次的持锁会话不匹配")
            self._claim = claim_active()
        self.security = security

    async def prepare(self, bound, arguments):
        """在 tool_start 前决策，通知后仍由宿主检查当前授权。"""
        from coding_agent.host.extensions import can_borrow_extensions, sources_current
        if not self._available() or bound not in self._bindings:
            return None
        name, execute, on_result = self._bindings[bound]
        request = await self._record(name, "proposed")
        arguments = deepcopy(arguments)
        if not await check_tool(self.config, self.extensions, name, arguments):
            await self._record(name, "denied", request)
            audit.info("tool=%r phase=denied", name)
            return None

        def still_allowed():
            return (self._available() and permits(self.config, name)
                    and (not self.extensions.active or can_borrow_extensions(self.extensions, self.config)))

        consumed = False

        async def checked(*, on_update=None):
            nonlocal consumed
            if consumed:
                return ToolResult(False, "执行授权已消费")
            consumed = True
            self.config.check_workspace_binding()
            if not still_allowed() or not await run_disk(sources_current, self.extensions):
                await self._record(name, "revoked", request)
                audit.info("tool=%r phase=revoked", name)
                return ToolResult(False, "轮次已结束或授权已失效")
            from coding_agent.host.session.export import known_keys, mask_known
            keys = known_keys(self.config)

            def clean(item):
                return replace(item, content=mask_known(item.content, keys), meta=mask_known(item.meta, keys)) if keys else item

            async def publish(item):
                sent = on_update(clean(item))
                if isawaitable(sent):
                    await sent

            updates = {"on_update": publish} if on_update is not None else {}
            async with AsyncExitStack() as scope:
                try:
                    if name == "browser" and arguments.get("action") == "stop":
                        await self._record(name, "cleanup", request)
                    elif self.security:
                        await scope.enter_async_context(self.security.guard("tool", name, request))
                except PermissionError as exc:
                    return ToolResult(False, str(exc))
                if (not still_allowed() or not await run_disk(source_current, name)
                        or request and not await run_disk(sources_current, self.extensions)):
                    await self._record(name, "revoked", request)
                    return ToolResult(False, "轮次已结束或授权已失效")
                audit.info("tool=%r phase=dispatch", name)
                try:
                    from coding_agent.host.storage import tool_access
                    with tool_access(self.config, name, still_allowed):
                        result = await execute(**arguments, **updates)
                except BaseException:
                    await self._record(name, "unknown", request)
                    audit.info("tool=%r phase=unknown", name)
                    raise
            outcome = "pending" if result.meta.get("requires_approval") else "success" if result.ok else "failure"
            await self._record(name, outcome, request)
            audit.info("tool=%r phase=%s", name, outcome)
            self.config.check_workspace_binding()
            if not still_allowed() or not await run_disk(sources_current, self.extensions):
                return ToolResult(False, "轮次已结束或授权已失效")
            if result.images and name != "read_image" and not (
                name == "browser" and arguments.get("action") == "screenshot" and self.config.image_input_supported
            ):
                return ToolResult(False, "该工具无权返回图片。")
            return clean(await filter_result(self.extensions, name, clean(result), on_result=on_result))

        return checked

    def bind(self, execute, name, *, on_result=None):
        async def bound(**kwargs):
            update = kwargs.pop("on_update", None)
            checked = await self.prepare(bound, kwargs)
            if checked is None:
                return ToolResult(False, "轮次未激活、已结束或安全策略拒绝执行")
            return await checked(on_update=update)
        self._bindings[bound] = name, execute, on_result
        return bound
