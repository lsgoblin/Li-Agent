"""通用 Agent 主循环：消费模型响应、执行工具并回灌结果。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from inspect import isawaitable
from functools import partial
from typing import Any
from time import monotonic
from uuid import uuid4

from agent_ai.types import StreamEvent
from agent_ai.retry import retry_delay

from .state import AgentState
from .events import EventHook, RunEvent
from .tools import ToolRegistry, ToolResult

StreamFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]]], AsyncIterator[StreamEvent]
]

PrepareMessagesFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]]],
    list[dict[str, Any]] | Awaitable[list[dict[str, Any]]],
]

StateHook = Callable[[AgentState], None | Awaitable[None]]
MAX_PARALLEL_TOOLS = 4


async def run(
    task: str,
    *,
    stream: StreamFn,
    tools: ToolRegistry,
    max_steps: int | None = None,
    max_retries: int = 0,
    retry_base_delay: float = 1.0,
    no_progress_limit: int = 3,
    prepare_messages: PrepareMessagesFn | None = None,
    initial_state: AgentState | None = None,
    on_checkpoint: StateHook | None = None,
    before_tools: StateHook | None = None,
    before_agent_start: Callable[[], Awaitable[bool]] | None = None,
    before_model_request: Callable[[], Awaitable[bool]] | None = None,
    prepare_tool: Callable[[Callable, dict], Awaitable[Callable | None]] | None = None,
    on_event: EventHook | None = None,
    has_steering: Callable[[], bool] | None = None,
) -> AgentState:
    """每步调用一次模型；仅在完整响应结束后执行工具。"""
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task 必须是非空字符串。")
    if max_steps is not None and (type(max_steps) is not int or max_steps < 1):
        raise ValueError("max_steps 必须是正整数或 None。")
    if type(max_retries) is not int or not 0 <= max_retries <= 10:
        raise ValueError("max_retries 必须在 0～10 之间。")
    if not 0 <= retry_base_delay <= 30:
        raise ValueError("retry_base_delay 必须在 0～30 之间。")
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
    if state.stop_reason in {"requires_approval", "no_progress", "interrupted_tools"}:
        raise ValueError(f"当前停止原因禁止自动恢复：{state.stop_reason}。")
    if not state.finished:
        state.stop_reason = ""
    schemas = [] if state.finished else tools.schemas()
    already_finished = state.finished

    stable = True
    checkpoint_failed = False
    turn_active = False
    active_tools: dict[str, tuple[StreamEvent, float]] = {}
    failure = ""
    run_id = uuid4().hex
    sequence = 0

    async def emit(kind, **data) -> None:
        nonlocal sequence, on_event
        sequence += 1
        if on_event is None:
            return
        try:
            event = RunEvent(kind, run_id, sequence, state.session_id, state.step, deepcopy(data))
            result = on_event(event)
            if isawaitable(result):
                await result
        except Exception as exc:
            # 显示失败不能打断工具结果配对或磁盘保存；不记录异常正文。
            on_event = None
            logging.getLogger(__name__).warning("运行事件回调已停用：%s", type(exc).__name__)

    async def checkpoint(*, before_request=False) -> None:
        nonlocal checkpoint_failed
        if on_checkpoint is not None:
            try:
                result = on_checkpoint(state)
                if isawaitable(result):
                    await result
            except asyncio.CancelledError:
                # 请求前尚无工具副作用，允许 finally 保存取消状态。执行后的检查点不可重试。
                checkpoint_failed = not before_request
                raise
            except BaseException:
                checkpoint_failed = True
                raise

    def can_run_parallel(call: StreamEvent) -> bool:
        try:
            tool = tools.get(call.tool_name)
        except KeyError:
            return False
        return tool.parallel_safe is True and not tool.supports_updates

    async def start_tool(call: StreamEvent, *, skipped: bool):
        arguments, execute, error = {}, None, None
        if not skipped:
            try:
                arguments = json.loads(call.tool_args_raw)
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数必须是 JSON 对象。")
                tool = tools.get(call.tool_name)
                if set(arguments) - set(tool.parameters.get("properties", {})):
                    raise ValueError("工具参数包含未声明的字段。")
                if prepare_tool is None:
                    execute = partial(tool.execute, **arguments)
                else:
                    execute = await prepare_tool(tool.execute, arguments)
                    if execute is None:
                        error = ToolResult(False, "宿主或插件安全策略拒绝执行")
            except Exception as exc:
                error = ToolResult(False, f"{type(exc).__name__}: {exc}")
        started = monotonic()
        active_tools[call.tool_call_id] = (call, started)
        await emit("tool_start", tool_call_id=call.tool_call_id, tool_name=call.tool_name,
                   arguments=call.tool_args_raw, skipped=skipped)

        async def update(result):
            await emit("tool_update", tool_call_id=call.tool_call_id, tool_name=call.tool_name,
                       result=result, elapsed=monotonic() - started)

        async def execute_tool():
            result = error
            if skipped:
                result = ToolResult(False, f"调用未执行：运行已停止（{state.stop_reason}）。")
            elif result is None:
                try:
                    result = await execute(on_update=update) if tool.supports_updates else await execute()
                except Exception as exc:
                    result = ToolResult(False, f"{type(exc).__name__}: {exc}")
            return call, arguments, result, monotonic() - started

        return execute_tool

    def append_tool_result(call: StreamEvent, arguments, result: ToolResult, *, skipped: bool = False) -> None:
        nonlocal failures
        if not skipped:
            if result.meta.get("requires_approval"):
                state.stop_reason = "requires_approval"
            else:
                action = [call.tool_name, arguments]
                if not result.ok:
                    # 同一错误可能来自不同文件。保留工具提供的稳定错误标识，忽略动态日志路径。
                    failures += 1
                    action.append(str(result.meta.get("error_signature", result.content)))
                signature = json.dumps(action, ensure_ascii=False, sort_keys=True)
                if state.record_action(signature, no_progress_limit) and not state.stop_reason:
                    state.stop_reason = "no_progress"
        state.messages.append({
            "role": "tool",
            "tool_call_id": call.tool_call_id,
            "content": result.to_message(),
            **({"images": result.images} if result.ok and result.images else {}),
            **({"approval_required": True,
                **({"approval_permissions": result.meta["approval_permissions"]}
                   if "approval_permissions" in result.meta else {}),
                **({"approval_contract": result.meta["approval_contract"]}
                   if "approval_contract" in result.meta else {})}
               if result.meta.get("requires_approval") else {}),
        })

    async def end_tool(call: StreamEvent, result: ToolResult, elapsed: float, *, skipped: bool = False) -> None:
        del active_tools[call.tool_call_id]
        if result.images:
            result = replace(result, images=[])
        await emit("tool_end", tool_call_id=call.tool_call_id, tool_name=call.tool_name,
                   result=result, skipped=skipped, elapsed=elapsed)

    async def run_parallel(group: list[StreamEvent]) -> None:
        completed = {}
        starts = [await start_tool(call, skipped=False) for call in group]
        async with asyncio.TaskGroup() as tasks:
            jobs = [tasks.create_task(execute()) for execute in starts]
            for ready in asyncio.as_completed(jobs):
                call, arguments, result, elapsed = await ready
                completed[call.tool_call_id] = (arguments, result)
                await end_tool(call, result, elapsed)

        # 完成事件可以乱序，动作签名和持久化消息仍按模型请求顺序写入。
        for call in group:
            append_tool_result(call, *completed[call.tool_call_id])

    try:
        await emit("run_start", turn_start_step=state.turn_start_step, tokens_out=state.tokens_out)
        if state.finished:
            return state
        if before_agent_start is not None and not await before_agent_start():
            state.stop_reason = "plugin_denied"
            return state
        step_limit = state.turn_start_step + max_steps if max_steps is not None else None
        answering = False
        while step_limit is None or state.step < step_limit:
            if has_steering is not None and has_steering():
                state.stop_reason = "steered"
                return state
            request_messages = state.messages
            request_tools = schemas
            if answering:
                # 仅用于本次发送，参与预算计算，不向会话追加虚构的用户消息。
                request_messages = [*state.messages, {
                    "role": "user", "content": "请根据已有信息直接给出最终答复，不要调用工具。",
                }]
                request_tools = []
            try:
                model_messages = (
                    prepare_messages(request_messages, request_tools)
                    if prepare_messages is not None
                    else request_messages
                )
                if isawaitable(model_messages):
                    model_messages = await model_messages
            except OverflowError:
                state.stop_reason = "context_overflow"
                return state

            await checkpoint(before_request=True)
            state.step += 1
            turn_active = True
            await emit("turn_start", message_index=len(state.messages), answer_only=answering)
            text: list[str] = []
            reasoning: list[str] = []
            calls: list[StreamEvent] = []
            finish_reason: str | None = None
            saw_done = False
            invalid = False

            attempt = 0
            while True:
                response = None
                received = False
                try:
                    if before_model_request is not None and not await before_model_request():
                        if attempt:
                            await emit("retry_end", outcome="重试失败", attempt=attempt)
                        state.stop_reason = "plugin_denied"
                        return state
                    response = stream(model_messages, request_tools)
                    async for event in response:
                        received = True
                        if saw_done:
                            invalid = True
                            continue
                        if event.kind == "text_delta":
                            text.append(event.text)
                            await emit("text_delta", text=event.text, message_index=len(state.messages))
                        elif event.kind == "reasoning_delta":
                            reasoning.append(event.text)
                            await emit("reasoning_delta", text=event.text, message_index=len(state.messages))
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
                    break
                except asyncio.CancelledError:
                    if attempt:
                        await emit("retry_end", outcome="重试已取消", attempt=attempt)
                    raise
                except Exception as exc:
                    delay = retry_delay(exc, attempt + 1, retry_base_delay)
                    if answering or received or delay is None or attempt >= max_retries:
                        if attempt:
                            await emit("retry_end", outcome="重试失败", attempt=attempt)
                        state.stop_reason = f"model_error:{type(exc).__name__}"
                        status = getattr(exc, "status_code", None)
                        if type(status) is int:
                            await emit("error", stop_reason=state.stop_reason, http_status=status)
                        return state
                    attempt += 1
                    retry_reason = type(exc).__name__
                finally:
                    close = getattr(response, "aclose", None)
                    if close is not None:
                        await close()
                await emit("retry_wait", attempt=attempt, max_retries=max_retries,
                           delay=delay, reason=retry_reason)
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    await emit("retry_end", outcome="重试已取消", attempt=attempt)
                    raise

            if invalid or not saw_done or finish_reason is None:
                if attempt:
                    await emit("retry_end", outcome="重试失败", attempt=attempt)
                state.stop_reason = "invalid_response"
                return state
            if finish_reason not in ("stop", "tool_calls"):
                if attempt:
                    await emit("retry_end", outcome="请求已恢复", attempt=attempt)
                state.stop_reason = f"model_{finish_reason}"
                return state
            if (finish_reason == "tool_calls") != bool(calls):
                if attempt:
                    await emit("retry_end", outcome="重试失败", attempt=attempt)
                state.stop_reason = "invalid_response"
                return state

            ids = [call.tool_call_id for call in calls]
            if len(set(ids)) != len(ids) or any(
                not call.tool_call_id or not call.tool_name for call in calls
            ):
                if attempt:
                    await emit("retry_end", outcome="重试失败", attempt=attempt)
                state.stop_reason = "invalid_response"
                return state

            if attempt:
                await emit("retry_end", outcome="请求已恢复", attempt=attempt)
            content = "".join(text)
            if answering and calls:
                state.stop_reason = "model_empty_answer"
                return state
            if finish_reason == "stop" and not content.strip():
                if has_steering is not None and has_steering():
                    state.stop_reason = "steered"
                    return state
                if answering or (step_limit is not None and state.step >= step_limit):
                    state.stop_reason = "model_empty_answer"
                    return state
                answering = True
                await checkpoint()
                turn_active = False
                await emit("turn_end", stop_reason="", persisted=on_checkpoint is not None)
                continue

            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": content or None,
                "reasoning_content": "".join(reasoning),
            }
            if calls:
                assistant["tool_calls"] = [
                    {
                        "id": call.tool_call_id,
                        **({"gemini": call.raw["gemini"]} if "gemini" in call.raw else {}),
                        "type": "function",
                        "function": {
                            "name": call.tool_name,
                            "arguments": call.tool_args_raw,
                        },
                    }
                    for call in calls
                ]
            await emit("message_end", message_index=len(state.messages), message=assistant)
            state.messages.append(assistant)

            if finish_reason == "stop":
                if has_steering is not None and has_steering():
                    state.stop_reason = "steered"
                    return state
                state.finished = True
                state.stop_reason = "done"
                return state

            stable = False
            if before_tools is not None:
                result = before_tools(state)
                if isawaitable(result):
                    await result

            failures = 0
            index = 0
            while index < len(calls):
                call = calls[index]
                group = [call]
                skipped = bool(state.stop_reason)
                if not skipped and can_run_parallel(call):
                    for following in calls[index + 1:index + MAX_PARALLEL_TOOLS]:
                        if not can_run_parallel(following):
                            break
                        group.append(following)
                index += len(group)
                if len(group) > 1:
                    await run_parallel(group)
                    continue

                execute = await start_tool(call, skipped=skipped)
                _, arguments, result, elapsed = await execute()
                append_tool_result(call, arguments, result, skipped=skipped)
                await end_tool(call, result, elapsed, skipped=skipped)

            # 不同参数交替失败时，仍需拦截整批原样循环。
            if (not state.stop_reason and failures == len(calls) and failures > 1
                    and state.repeated_failure_batch(failures, no_progress_limit)):
                state.stop_reason = "no_progress"
            stable = True
            try:
                await checkpoint()
            except Exception:
                stable = False
                raise
            turn_active = False
            await emit("turn_end", stop_reason=state.stop_reason, persisted=on_checkpoint is not None)
            if state.stop_reason:
                return state

        state.stop_reason = "max_steps"
        return state

    except asyncio.CancelledError:
        failure = "cancelled" if stable else "interrupted_tools"
        if stable and not already_finished:
            state.stop_reason = "cancelled"
        raise
    except Exception as exc:
        failure = f"{'checkpoint_error' if checkpoint_failed else 'runtime_error'}:{type(exc).__name__}"
        raise
    finally:
        persisted = False
        try:
            if stable and not checkpoint_failed and not already_finished:
                await checkpoint()
                persisted = on_checkpoint is not None
        except BaseException as exc:
            failure = f"checkpoint_error:{type(exc).__name__}"
            raise
        finally:
            reason = failure or state.stop_reason
            for call, started in active_tools.values():
                await emit("tool_end", tool_call_id=call.tool_call_id, tool_name=call.tool_name,
                           result=None, interrupted=True, elapsed=monotonic() - started)
            if turn_active:
                await emit("turn_end", stop_reason=reason, persisted=persisted)
            if failure or reason == "plugin_denied" or reason.startswith(("model_", "invalid_response", "context_overflow")):
                await emit("error", stop_reason=reason)
            await emit("run_end", stop_reason=reason, finished=state.finished and not failure,
                       persisted=persisted, tokens_in=state.tokens_in, tokens_out=state.tokens_out,
                       interrupted_tools=not stable)
