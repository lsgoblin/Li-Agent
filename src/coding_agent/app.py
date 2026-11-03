"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from pathlib import Path

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.events import EventHook
from agent_core.state import AgentState

from .config import Config
from .core.context import CompactPolicy, SummaryContext
from .core.session import SessionStore
from .core.tools import build_default_registry


async def _disk(function, *args, **kwargs):
    """取消时先等正在写入的快照结束，再释放会话锁。"""
    work = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        await work
        raise


async def _execute(task: str, config: Config, store: SessionStore, initial: AgentState, *, on_event: EventHook | None = None) -> AgentState:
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
    context.restore(initial)

    async def checkpoint(state: AgentState) -> None:
        context.flush(state)
        await _disk(store.append_step, state.session_id, state)

    async def before_tools(state: AgentState) -> None:
        await _disk(store.begin_tools, state.session_id, state)

    state = await run(
        task,
        stream=stream,
        tools=build_default_registry(config.workspace),
        max_steps=config.max_steps,
        no_progress_limit=config.no_progress_limit,
        prepare_messages=context,
        initial_state=initial,
        on_checkpoint=checkpoint,
        before_tools=before_tools,
        on_event=on_event,
    )
    context.flush(state)
    return state


async def run_task(task: str, config: Config, *, store: SessionStore | None = None, on_event: EventHook | None = None) -> AgentState:
    """创建会话，执行任务并逐步保存。"""
    workspace = Path(config.workspace).resolve()
    if not workspace.is_dir():
        raise ValueError("工作区不存在或不是目录。")
    store = store or SessionStore(config.session_dir)
    session_id = await _disk(store.new_session, task, workspace=workspace)
    with store.claim(session_id):
        initial = await _disk(store.load, session_id)
        return await _execute(task, replace(config, workspace=str(workspace)), store, initial, on_event=on_event)


async def resume_task(session_id: str, config: Config, *, store: SessionStore | None = None, on_event: EventHook | None = None) -> AgentState:
    """从完整快照续跑；工具状态不确定时拒绝自动恢复。"""
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        initial = await _disk(store.load, session_id)
        workspace = await _disk(store.workspace, session_id)
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能自动恢复。")
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        return await _execute(task, replace(config, workspace=workspace), store, initial, on_event=on_event)


async def submit_turn(session_id: str, prompt: str, config: Config, *, store: SessionStore | None = None, on_event: EventHook | None = None) -> AgentState:
    """重新打开正常完成的会话，保存新要求后执行；不等同于恢复。"""
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        initial = await _disk(store.load, session_id)
        workspace = await _disk(store.workspace, session_id)
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能追加要求。")
        initial = initial.next_turn(prompt)
        await _disk(store.append_step, session_id, initial)
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        return await _execute(task, replace(config, workspace=workspace), store, initial, on_event=on_event)
