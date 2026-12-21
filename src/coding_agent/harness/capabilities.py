"""在一次输入预检和执行间共享同一份工具、技能和提示词。"""

from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from agent_core.tools import ToolRegistry

from ..config import Config
from ..core.extensions import ExtensionDiagnostic, ExtensionRuntime, WorkspaceExtensions
from ..prompts.builder import build_preview
from ..plugin_runtime.permissions import ToolScope
from ..core.skills import SkillCatalog
from .workspace import shell_path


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

    @property
    def protected(self):
        from ..builtin.registry import BUILTINS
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
