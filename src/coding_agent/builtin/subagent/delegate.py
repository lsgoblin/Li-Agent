"""委派的超时、取消和结果配对。会话创建与审批仅由宿主执行。"""

import asyncio
from ...core.disk import run_disk


async def supervise(run_child, save_stop, report, on_update, timeout):
    child = asyncio.create_task(run_child())
    cleanup = None

    def stop_child() -> asyncio.Task[str]:
        nonlocal cleanup

        async def stop() -> str:
            if not child.done():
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
            return report("timed_out", f"超时（{timeout:g} 秒）", detail)
        try:
            state = child.result()
        except Exception as exc:
            detail = await asyncio.shield(stop_child())
            return report("failed", "失败", f"{type(exc).__name__}。{detail}")
        if state.finished:
            return report("done", "已完成", state.messages[-1].get("content") or "子会话没有返回正文。")
        if state.stop_reason == "requires_approval":
            detail = await asyncio.shield(stop_child())
            return report("failed", "失败", "当前聊天无法显示审批面板，命令未执行。" + detail)
        return report("failed", "失败", state.stop_reason)
    except asyncio.CancelledError:
        stopping = stop_child()
        while not stopping.done():
            try:
                await asyncio.shield(stopping)
            except asyncio.CancelledError:
                continue
        await on_update(report("cancelled", "已取消", stopping.result()))
        raise
