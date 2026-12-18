"""在一次输入预检和执行间共享同一份工具、技能和提示词。"""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from agent_core.tools import ToolRegistry

from ..config import Config
from ..core.extensions import ExtensionDiagnostic, ExtensionRuntime, WorkspaceExtensions
from ..core.prompt import build_prompt_sections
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

    @cached_property
    def prompt(self):
        """首次预检或请求时读取项目规则，后续请求复用。由 run_disk 调用。"""
        config = self.config
        sections, paths = build_prompt_sections(
            Path(config.workspace), self.registry.names(), shell_path(config),
            config.input_token_budget, self.catalog)
        if self.scoped:
            sections.append(("system", "用户限定仅在工作区内写入。脚本、重定向、缓存、临时文件和清理也必须在工作区内，禁止写入 /tmp。"))
        return "\n\n".join(text for _, text in sections), tuple(sections), paths
