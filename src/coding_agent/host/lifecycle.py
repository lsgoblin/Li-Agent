"""每轮独立绑定工具。借入的聊天或父轮扩展由其宿主清理。"""

from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from itertools import chain

from coding_agent.plugin_runtime.services import ServicePlan

from coding_agent.host.policy import selected
from coding_agent.host.catalog import PACKAGES, TOOL_GROUPS, ToolInfo

from coding_agent.host.config import Config
from coding_agent.core.builtin_commands import COMMAND_NAMES
from coding_agent.host.disk import run_disk
from coding_agent.host.extensions import ExtensionRuntime, WorkspaceExtensions, can_borrow_extensions, load_workspace_extensions
from coding_agent.host.safety import project_only
from coding_agent.core.skills import SkillCatalog
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.host.permissions import ToolScope, permits
from coding_agent.host.storage import turn_state
from coding_agent.host.presets import check_required
from coding_agent.plugin_runtime.inventory import OPERATIONS
from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.capabilities import AgentCapabilities
from coding_agent.host.workspace import shell_path


@dataclass(frozen=True)
class AgentRuntime:
    config: Config
    catalog: SkillCatalog
    borrowed: WorkspaceExtensions | ExtensionRuntime | None
    services: ServicePlan

    @asynccontextmanager
    async def turn(self, messages, *, delegation=False, delegated=False, activate=True, discover_mcp=None, mcp_calls=None,
                   manual_delegation=False):
        await run_disk(self.config.check_workspace_binding)
        async with self.services.open(activate=activate) as bound:
            async with self._bind(messages, bound, delegation, delegated, activate, discover_mcp,
                                  mcp_calls, manual_delegation) as caps:
                yield caps

    @asynccontextmanager
    async def _bind(self, messages, bound_services, delegation, delegated, activate, discover_mcp,
                    mcp_calls, manual_delegation):
        config = self.config
        scoped = config.effective_permissions == "workspace-write" or project_only(messages)
        delegate = delegation and not scoped and not delegated and (manual_delegation or config.auto_delegate)
        tools = build_default_registry(
            config.workspace, bash_path=shell_path(config), bash_options=config.bash_options,
            bash_fallback_encoding=config.bash_fallback_encoding, discovery_tools=config.discovery_tools,
            skill_catalog=self.catalog, config=config, scoped=scoped, delegation=delegate)
        # Register cleanup before the first await, including the borrow check.
        scope = owned_extensions = None
        resources = AsyncExitStack()
        if cleanup := getattr(tools, "aclose", None):
            resources.push_async_callback(cleanup)
        try:
            builtin_names = set(tools.names())
            extensions = self.borrowed
            if delegated:
                # A child never borrows or loads project/user code, even on resume.
                extensions = ExtensionRuntime(root=config._bound_root)
            if not delegated and (extensions is None or not await run_disk(can_borrow_extensions, extensions, config)):
                extensions, diagnostics = load_workspace_extensions(
                    tools, config, reserved_commands=COMMAND_NAMES, activate=activate, retain=True)
                owned_extensions = extensions
            else:
                diagnostics = extensions.add_tools(tools)
            scope = ToolScope(config, extensions, activate=activate)
            check_required(config, extensions)
            # 扩展可能跨轮复用工具对象，仅复制声明，保留原回调及其资源。
            registry = bound_services["tools"]()
            records = {}
            dynamic, sources = (), {}
            if config.isolate_plugins and not scoped and not delegated:
                from coding_agent.host.isolated import isolated_tools
                sandboxed, warnings = await run_disk(isolated_tools, config)
                diagnostics = (*diagnostics, *warnings)
                for tool in sandboxed:
                    tools.register(tool)
            if ((activate if discover_mcp is None else discover_mcp) and not scoped and not delegated
                    and config.effective_permissions != "read-only" and selected(config, "builtin.mcp")):
                discover = interface("builtin.mcp").discover
                dynamic, sources, warnings = await discover(config, resources, mcp_calls)
                diagnostics = (*diagnostics, *warnings)
            # Only host-discovered tools may use the reserved MCP prefix.
            for tool in chain((t for t in tools if not t.name.startswith("mcp__")), dynamic):
                name = tool.name
                if not permits(config, name) or (config.effective_permissions == "read-only" and name not in builtin_names):
                    continue
                if name in TOOL_GROUPS and name not in builtin_names:
                    continue
                item = PACKAGES.get(TOOL_GROUPS.get(name))
                restricted = item.manifest.restricted if item else ()
                if delegated and ("child" in restricted or name not in builtin_names):
                    continue
                if scoped and ("workspace" in restricted or name not in builtin_names):
                    continue
                bound = replace(tool, parameters=deepcopy(tool.parameters))
                if item and OPERATIONS.get(item.descriptor.id) == "delegate":
                    await run_disk(interface(item.descriptor.id).schema, config, bound.parameters)
                if callable(bound.execute):
                    bound.execute = scope.bind(bound.execute, name)
                registry.register(bound)
                info = sources.get(name) or getattr(tools, "records", {}).get(name)
                if info is None:
                    owner = next((r for r in extensions._runtimes() if name in r.tools.names()), None)
                    source = (owner.descriptor.id if owner and owner.descriptor else
                              str(owner.path) if owner else "host")
                    info = ToolInfo(name, tool.description, source, "tools", tool.description, "")
                records[name] = info
            with turn_state(config, extensions, activate):
                yield AgentCapabilities(config, registry, self.catalog, extensions, diagnostics, scoped, scope,
                                        records, delegated, bound_services)
        finally:
            if scope is not None:
                scope.close()
            try:
                await resources.aclose()
            finally:
                if owned_extensions is not None:
                    owned_extensions.cleanup()
