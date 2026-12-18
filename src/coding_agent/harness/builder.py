"""CLI、SDK 与 RPC 共用的默认组合。"""

from ..config import Config
from ..core.disk import run_disk
from ..core.extensions import ExtensionRuntime, WorkspaceExtensions
from ..core.skills import SkillCatalog, discover_skills
from .runtime import AgentRuntime
from .workspace import bind_workspace


class AgentBuilder:
    @staticmethod
    async def build(
        config: Config, extensions: WorkspaceExtensions | ExtensionRuntime | None = None,
        *, catalog: SkillCatalog | None = None,
    ) -> AgentRuntime:
        config = await run_disk(bind_workspace, config, config.workspace)
        if catalog is None:
            catalog = await run_disk(discover_skills, config)
        return AgentRuntime(config, catalog, extensions)
