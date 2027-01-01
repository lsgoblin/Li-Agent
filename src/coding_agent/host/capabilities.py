"""在一次输入预检和执行间共享同一份工具、技能和提示词。"""

from dataclasses import dataclass, field, replace
from collections.abc import Mapping
from functools import cached_property
from pathlib import Path

from agent_core.tools import ToolRegistry, ToolResult

from coding_agent.host.config import Config
from coding_agent.host.extensions import ExtensionDiagnostic, ExtensionRuntime, WorkspaceExtensions
from coding_agent.host.security import Security
from coding_agent.prompts.builder import build_preview
from coding_agent.host.permissions import ToolScope
from coding_agent.core.skills import SkillCatalog
from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.catalog import TOOL_GROUPS
from coding_agent.plugin_runtime.inventory import OPERATIONS
from coding_agent.host.workspace import shell_path


async def _unavailable_tool(**kwargs) -> ToolResult:
    """兼容只有声明的旧扩展。不给它绑定任何执行权限。"""
    return ToolResult(False, "扩展工具缺少执行入口")


@dataclass(frozen=True)
class AgentCapabilities:
    config: Config
    registry: ToolRegistry
    catalog: SkillCatalog
    extensions: WorkspaceExtensions | ExtensionRuntime
    diagnostics: tuple[ExtensionDiagnostic, ...]
    scoped: bool
    scope: ToolScope
    tool_info: dict = field(default_factory=dict)
    delegated: bool = False
    services: Mapping = field(default_factory=dict, repr=False)

    def new_registry(self) -> ToolRegistry:
        return self.services.get("tools", ToolRegistry)()

    def execution_tools(self, security: Security, *, dispatch_child=None, on_child_result=None) -> ToolRegistry:
        """在会话锁内完成绑定，保留预检的声明、顺序、提示词及已激活的资源。"""
        self.scope.bind_session(security)
        tools = self.new_registry()
        for tool in self.registry:
            owner = TOOL_GROUPS.get(tool.name)
            if OPERATIONS.get(owner) == "delegate":
                if self.delegated or self.scoped or not callable(dispatch_child):
                    raise PermissionError("缺少本轮委派权限或执行入口")
                execute = interface(owner).create_delegate_tool(dispatch_child).execute
                tool = replace(tool, execute=self.scope.bind(execute, tool.name, on_result=on_child_result))
            elif not callable(tool.execute):
                tool = replace(tool, execute=_unavailable_tool)
            tools.register(replace(tool))
        return tools

    @property
    def protected(self):
        from coding_agent.host.catalog import BUILTINS
        active = {item.source for item in self.tool_info.values()}
        return tuple(d.id for d in BUILTINS if d.id in active and {"storage", "prompts"}.issubset(d.capabilities))

    @cached_property
    def preview(self):
        config = self.config
        return build_preview(Path(config.workspace), self.registry.names(), shell_path(config),
                             config.input_token_budget, self.catalog, config=config,
                             tool_info=self.tool_info, extensions=self.extensions, scoped=self.scoped,
                             delegated=self.delegated)

    @cached_property
    def prompt(self):
        return self.preview.text, self.preview.measurement, self.preview.paths
