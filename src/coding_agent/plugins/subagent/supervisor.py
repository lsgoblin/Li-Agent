"""超时和父任务取消共用一次清理，直到子任务和在途落盘结束。"""

import asyncio
from dataclasses import dataclass

from agent_core.tools import ToolPersistenceError

from coding_agent.host.disk import run_disk


@dataclass(frozen=True)
class DelegationUpdate:
    status: str
    label: str
    detail: str = ""


async def supervise(run_child, save_stop, notify, timeout: float, control=None) -> DelegationUpdate:
    child = asyncio.create_task(run_child())
    cleanup = None

    def stop_child() -> asyncio.Task[str]:
        nonlocal cleanup

        async def stop() -> str:
            if not child.done() and not child.cancelling():
                child.cancel()
            await asyncio.gather(child, return_exceptions=True)
            try:
                return await run_disk(save_stop)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"无法确认子会话的保存状态（{type(exc).__name__}）。"

        # 超时收尾期间按 Ctrl+C 也只请求一次取消，并等待同一次清理。
        if cleanup is None:
            cleanup = asyncio.create_task(stop())
        return cleanup

    try:
        done, _ = await asyncio.wait((child,), timeout=timeout)
        if not done:
            detail = await asyncio.shield(stop_child())
            return DelegationUpdate("timed_out", f"超时（{timeout:g} 秒）", detail)
        if control and control.requested:
            detail = await asyncio.shield(stop_child())
            return DelegationUpdate("cancelled", "已单独停止", detail)
        try:
            state = child.result()
        except ToolPersistenceError:
            raise
        except Exception as exc:
            detail = await asyncio.shield(stop_child())
            return DelegationUpdate("failed", "失败", f"{type(exc).__name__}。{detail}")
        if state.finished:
            return DelegationUpdate("done", "已完成", state.messages[-1].get("content") or "子会话没有返回正文。")
        if state.stop_reason == "requires_approval":
            detail = await asyncio.shield(stop_child())
            return DelegationUpdate("failed", "失败", "当前聊天无法显示审批面板，命令未执行。" + detail)
        return DelegationUpdate("failed", "失败", state.stop_reason)
    except asyncio.CancelledError:
        stopping = stop_child()
        while not stopping.done():
            try:
                await asyncio.shield(stopping)
            except asyncio.CancelledError:
                continue
        await notify(DelegationUpdate("cancelled", "已取消", stopping.result()))
        raise
