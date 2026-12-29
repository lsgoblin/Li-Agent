"""决策只允许收紧宿主策略。每个回调收到独立字典，不能替换参数或审批凭据。

按实例和登记顺序串行处理，只有显式 True 通过，拒绝即停止。异常及超时拒绝，
外层取消传播。after_tool_call 只能屏蔽返回正文，不改工具状态、审批或副作用。
旧 before_tool 仍接收名称。同步回调必须短小，超时只能在返回后判定。
"""

import asyncio
from copy import deepcopy
from inspect import isawaitable
import logging

from agent_core.tools import ToolResult

TIMEOUT = 5.0
NAMES = frozenset({"before_agent_start", "before_model_request", "before_tool_call",
                   "after_tool_call", "before_compaction"})


async def invoke(callback, value):
    task = asyncio.current_task()
    pending = task.cancelling()
    try:
        async with asyncio.timeout(TIMEOUT) as timer:
            result = callback(value)
            if isawaitable(result):
                result = await result
    finally:
        # timeout 已撤回自己的取消；回调即使吞掉 CancelledError 也不能恢复外层操作。
        if task.cancelling() > pending:
            raise asyncio.CancelledError
    if timer.expired() or asyncio.get_running_loop().time() >= timer.when():
        raise TimeoutError
    return result


async def decide(extensions, kind, **data):
    for runtime in extensions._runtimes():
        for callback in tuple(runtime.decisions.get(kind, ())):
            try:
                if await invoke(callback, deepcopy(data)) is not True:
                    return False
            except (Exception, SystemExit) as exc:
                warning = runtime._warning(f"决策 Hook {kind} 失败，已拒绝：{type(exc).__name__}")
                if warning not in runtime.diagnostics:
                    runtime.diagnostics.append(warning)
                logging.getLogger("coding_agent.plugins").warning("%s: %s", runtime.path, warning.message)
                return False
    return True


async def filter_result(extensions, name, result, *, on_result=None):
    allowed = await decide(extensions, "after_tool_call", tool_name=name, result=result)
    if not allowed:
        result = ToolResult(result.ok, "工具结果已由插件策略隐藏", result.meta)
    if on_result is not None:
        await on_result(result, hidden=not allowed)
    return result
