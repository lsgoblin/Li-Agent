"""组装模型、编程工具和上下文策略，供 CLI 与评测调用。"""

from __future__ import annotations

from functools import partial

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState

from .config import Config
from .core.context import CompactPolicy, compact
from .core.tools import build_default_registry


async def run_task(task: str, config: Config) -> AgentState:
    """为一次任务绑定预算、模型参数与工作区工具。"""
    policy = CompactPolicy(
        input_token_budget=config.input_token_budget,
    )

    def prepare_messages(messages, schemas):
        return compact(messages, policy, tools=schemas)

    stream = partial(
        stream_chat,
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
        max_tokens=config.max_output_tokens,
    )

    return await run(
        task,
        stream=stream,
        tools=build_default_registry(config.workspace),
        max_steps=config.max_steps,
        no_progress_limit=config.no_progress_limit,
        prepare_messages=prepare_messages,
    )