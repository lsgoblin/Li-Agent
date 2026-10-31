"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

from functools import partial

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.state import AgentState

from .config import Config
from .core.context import CompactPolicy, SummaryContext
from .core.tools import build_default_registry


async def run_task(task: str, config: Config) -> AgentState:
    """为一次任务绑定预算、模型参数与工作区工具。"""
    stream = partial(
        stream_chat,
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
        max_tokens=config.max_output_tokens,
    )

    context = SummaryContext(
        CompactPolicy(input_token_budget=config.input_token_budget),
        stream,
        enabled=config.use_summary,
    )
    state = await run(
        task,
        stream=stream,
        tools=build_default_registry(config.workspace),
        max_steps=config.max_steps,
        no_progress_limit=config.no_progress_limit,
        prepare_messages=context,
    )
    context.flush(state)
    return state
