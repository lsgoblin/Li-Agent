"""CLI、SDK 与 RPC 共用的默认组合。"""

from coding_agent.host.config import Config
from coding_agent.host.disk import run_disk
from coding_agent.host.extensions import ExtensionRuntime, WorkspaceExtensions
from coding_agent.host.skills import SkillCatalog, discover_skills
from coding_agent.host.presets import apply_preset
from coding_agent.host.lifecycle import AgentRuntime
from coding_agent.host.services import turn_plan
from coding_agent.host.workspace import bind_workspace


class AgentBuilder:
    @staticmethod
    async def build(
        config: Config, extensions: WorkspaceExtensions | ExtensionRuntime | None = None,
        *, catalog: SkillCatalog | None = None,
    ) -> AgentRuntime:
        config = await run_disk(bind_workspace, config, config.workspace)
        config = await run_disk(apply_preset, config)
        services = turn_plan(config)
        # 借入快照不能扩大当前工作区的技能来源、读取授权或命令权限。
        current = await run_disk(discover_skills, config)
        if catalog != current:
            catalog = current
        return AgentRuntime(config, catalog, extensions, services)
