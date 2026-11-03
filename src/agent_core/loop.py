"""通用 Agent 主循环：消费模型响应、执行工具并回灌结果。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from copy import deepcopy
from inspect import isawaitable
from typing import Any

from agent_ai.types import StreamEvent

from .state import AgentState
from .tools import ToolRegistry, ToolResult

StreamFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]]], AsyncIterator[StreamEvent]
]

PrepareMessagesFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]]],
    list[dict[str, Any]] | Awaitable[list[dict[str, Any]]],
]

StateHook = Callable[[AgentState], None | Awaitable[None]]


async def run(
    task: str,
    *,
    stream: StreamFn,
    tools: ToolRegistry,
    max_steps: int = 40,
    no_progress_limit: int = 3,
    prepare_messages: PrepareMessagesFn | None = None,
    initial_state: AgentState | None = None,
    on_checkpoint: StateHook | None = None,
    before_tools: StateHook | None = None,
) -> AgentState:
    """每步调用一次模型；仅在完整响应结束后执行工具。"""
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task 必须是非空字符串。")
    if type(max_steps) is not int or max_steps < 1:
        raise ValueError("max_steps 必须是正整数。")
    if type(no_progress_limit) is not int or no_progress_limit < 1:
        raise ValueError("no_progress_limit 必须是正整数。")

    if initial_state is not None and not isinstance(initial_state, AgentState):
        raise ValueError("initial_state 必须是 AgentState。")
    state = deepcopy(initial_state) if initial_state is not None else AgentState(
        messages=[{"role": "user", "content": task}]
    )
    for name in ("step", "tokens_in", "tokens_out", "turn_start_step"):
        value = getattr(state, name)
        if type(value) is not int or value < 0:
            raise ValueError(f"恢复字段 {name} 必须是非负整数。")
    if state.turn_start_step > state.step:
        raise ValueError("本轮起始步数不能超过累计步数。")
    if not isinstance(state.messages, list) or any(not isinstance(m, dict) for m in state.messages):
        raise ValueError("恢复消息必须是字典列表。")
    if type(state.finished) is not bool or not isinstance(state.stop_reason, str):
        raise ValueError("恢复状态的完成标记或停止原因无效。")
    if state.finished != (state.stop_reason == "done"):
        raise ValueError("恢复完成标记与停止原因不一致。")
    first_task = next((m.get("content") for m in state.messages if m.get("role") == "user"), None)
    if first_task != task:
        raise ValueError("恢复状态与原始任务不一致。")
    if state.finished:
        return state
    if state.stop_reason in {"requires_approval", "no_progress", "interrupted_tools"}:
        raise ValueError(f"当前停止原因禁止自动恢复：{state.stop_reason}。")
    state.stop_reason = ""
    schemas = tools.schemas()

    stable = True
    checkpoint_failed = False

    async def checkpoint() -> None:
        nonlocal checkpoint_failed
        if on_checkpoint is not None:
            try:
                result = on_checkpoint(state)
                if isawaitable(result):
                    await result
            except BaseException:
                checkpoint_failed = True
                raise

    try:
        for step in range(state.step + 1, state.turn_start_step + max_steps + 1):
            try:
                model_messages = (
                    prepare_messages(state.messages, schemas)
                    if prepare_messages is not None
                    else state.messages
                )
                if isawaitable(model_messages):
                    model_messages = await model_messages
            except OverflowError:
                state.stop_reason = "context_overflow"
                return state

            await checkpoint()
            state.step = step
            text: list[str] = []
            reasoning: list[str] = []
            calls: list[StreamEvent] = []
            finish_reason: str | None = None
            saw_done = False
            invalid = False

            try:
                async for event in stream(model_messages, schemas):
                    if saw_done:
                        invalid = True
                        continue
                    if event.kind == "text_delta":
                        text.append(event.text)
                    elif event.kind == "reasoning_delta":
                        reasoning.append(event.text)
                    elif event.kind == "tool_call":
                        calls.append(event)
                    elif event.kind == "usage" and event.usage is not None:
                        state.tokens_in += event.usage.prompt_tokens
                        state.tokens_out += event.usage.completion_tokens
                    elif event.kind == "done":
                        saw_done = True
                        finish_reason = event.finish_reason
                    else:
                        invalid = True
            except Exception as exc:
                state.stop_reason = f"model_error:{type(exc).__name__}"
                return state

            if invalid or not saw_done or finish_reason is None:
                state.stop_reason = "invalid_response"
                return state
            if finish_reason not in ("stop", "tool_calls"):
                state.stop_reason = f"model_{finish_reason}"
                return state
            if (finish_reason == "tool_calls") != bool(calls):
                state.stop_reason = "invalid_response"
                return state

            ids = [call.tool_call_id for call in calls]
            if len(set(ids)) != len(ids) or any(
                not call.tool_call_id or not call.tool_name for call in calls
            ):
                state.stop_reason = "invalid_response"
                return state

            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": "".join(text) or None,
                "reasoning_content": "".join(reasoning),
            }
            if calls:
                assistant["tool_calls"] = [
                    {
                        "id": call.tool_call_id,
                        "type": "function",
                        "function": {
                            "name": call.tool_name,
                            "arguments": call.tool_args_raw,
                        },
                    }
                    for call in calls
                ]
            state.messages.append(assistant)

            if finish_reason == "stop":
                state.finished = True
                state.stop_reason = "done"
                return state

            stable = False
            if before_tools is not None:
                result = before_tools(state)
                if isawaitable(result):
                    await result

            for call in calls:
                if state.stop_reason:
                    result = ToolResult(
                        False, f"调用未执行：运行已停止（{state.stop_reason}）。"
                    )
                else:
                    try:
                        arguments = json.loads(call.tool_args_raw)
                        if not isinstance(arguments, dict):
                            raise ValueError("工具参数必须是 JSON 对象。")
                        tool = tools.get(call.tool_name)
                        allowed = set(tool.parameters.get("properties", {}))
                        if set(arguments) - allowed:
                            raise ValueError("工具参数包含未声明的字段。")
                        result = await tool.execute(**arguments)
                    except Exception as exc:
                        result = ToolResult(False, f"{type(exc).__name__}: {exc}")

                    if result.meta.get("requires_approval"):
                        state.stop_reason = "requires_approval"
                    else:
                        signature = (
                            json.dumps(
                                [call.tool_name, arguments],
                                ensure_ascii=False,
                                sort_keys=True,
                            )
                            if result.ok else f"error:{result.content}"
                        )
                        if state.record_action(signature, no_progress_limit):
                            state.stop_reason = "no_progress"

                state.messages.append({
                    "role": "tool",
                    "tool_call_id": call.tool_call_id,
                    "content": result.to_message(),
                })

            stable = True
            await checkpoint()
            if state.stop_reason:
                return state

        state.stop_reason = "max_steps"
        return state

    except asyncio.CancelledError:
        if stable:
            state.stop_reason = "cancelled"
        raise
    finally:
        if stable and not checkpoint_failed:
            await checkpoint()
