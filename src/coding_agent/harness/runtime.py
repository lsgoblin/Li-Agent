"""每轮独立绑定工具。借入的聊天或父轮扩展由其宿主清理。"""

from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial

from agent_core.tools import Tool, ToolRegistry

from ..config import Config
from ..core.builtin_commands import COMMAND_NAMES
from ..core.disk import run_disk
from ..core.extensions import ExtensionRuntime, WorkspaceExtensions, can_borrow_extensions, load_workspace_extensions
from ..core.safety import project_only
from ..core.skills import SkillCatalog
from ..core.tools import build_default_registry
from .capabilities import AgentCapabilities
from .workspace import shell_path


DELEGATE_TASK = Tool(
    "delegate_task",
    "把一项可独立完成的工作交给当前已配置模型上的子 Agent，等待并使用返回结果继续原任务。"
    "子 Agent 与你共用工作区和工具权限，但会话独立，只收到 task 中的说明。"
    "请明确交付内容、必要上下文及是否只读，一次委派一项。",
    {"type": "object", "properties": {"task": {"type": "string", "description": "完整的子任务说明"}},
     "required": ["task"], "additionalProperties": False},
    supports_updates=True,
)


@dataclass(frozen=True)
class AgentRuntime:
    config: Config
    catalog: SkillCatalog
    borrowed: WorkspaceExtensions | ExtensionRuntime | None

    @asynccontextmanager
    async def turn(self, messages, *, delegation=False, activate=True):
        config = self.config
        await run_disk(config.check_workspace_binding)
        scoped = project_only(messages)
        tools = build_default_registry(
            config.workspace, bash_path=shell_path(config), bash_options=config.bash_options,
            bash_fallback_encoding=config.bash_fallback_encoding, discovery_tools=config.discovery_tools,
            skill_catalog=self.catalog)
        if delegation and not scoped:
            tools.register(replace(DELEGATE_TASK))
        extensions = self.borrowed
        owned = extensions is None or not await run_disk(can_borrow_extensions, extensions, config)
        if owned:
            extensions, diagnostics = load_workspace_extensions(
                tools, config, reserved_commands=COMMAND_NAMES, activate=activate)
        else:
            diagnostics = extensions.add_tools(tools)
        try:
            # 扩展可能跨轮复用工具对象，仅复制声明，保留原回调及其资源。
            registry = ToolRegistry()
            allowed = {"read", "edit", "write", "bash"}
            if config.discovery_tools:
                allowed.update(("find", "ls", "grep"))
            for tool in tools:
                name = tool.name
                if scoped and name not in allowed:
                    continue
                bound = replace(tool, parameters=deepcopy(tool.parameters))
                if scoped and name == "bash":
                    bound.execute = partial(bound.execute, project_only=True)
                registry.register(bound)
            yield AgentCapabilities(config, registry, self.catalog, extensions, diagnostics, scoped)
        finally:
            # 仅检查时加载器已在注册后释放实例。
            if owned and activate:
                extensions.cleanup()
