"""编程助手的组装入口，供 CLI 和后续评测执行器调用。

当前组装模型流、工具和运行参数。安全策略、上下文和会话仍是待实现的
应用能力，完成后在这里接入，不让 agent_core 反向依赖编程应用。
"""

from __future__ import annotations

from functools import partial

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState

from .config import Config
from .core.tools import build_default_registry


async def run_task(task: str, config: Config) -> AgentState:
    """为一次任务组装依赖并调用通用运行时。"""
    stream = partial(
        stream_chat,
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
    )
    return await run(
        task,
        stream=stream,
        tools=build_default_registry(config.workspace),
        max_steps=config.max_steps,
        no_progress_limit=config.no_progress_limit,
    )
