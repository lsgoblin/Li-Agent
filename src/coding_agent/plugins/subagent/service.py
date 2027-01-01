"""单层委派的审批接续。会话的创建、锁、权限检查和决定落盘留在宿主。"""

import asyncio
from collections.abc import Awaitable, Callable

from agent_core.state import AgentState

from coding_agent.host.session.approval import StaleApprovalError
from .supervisor import DelegationUpdate, supervise


async def run_delegation(
    *,
    start: Callable[[], Awaitable[AgentState]],
    approval_details: Callable[[], Awaitable[dict]],
    choose_approval: Callable[[dict], Awaitable[str | None]],
    decide_approval: Callable[[str, str], Awaitable[AgentState]],
    save_stop: Callable[[], str],
    notify: Callable[[DelegationUpdate], Awaitable[None]],
    timeout: float,
    control=None,
) -> DelegationUpdate:
    """每次审批均重新读取绑定的请求，失效的批准不能用于下一次请求。"""
    async def run_child() -> AgentState:
        state = await start()
        while state.stop_reason == "requires_approval":
            details = await approval_details()
            await notify(DelegationUpdate("waiting_approval", "等待审批"))
            choice = await choose_approval(details)
            # 面板可能在清理时吞掉 CancelledError 并返回旧选择。
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError
            if choice == "stop_child" and control is not None:
                control.requested = True
                raise asyncio.CancelledError
            if choice is None:
                break
            if choice not in ("approve", "reject"):
                raise ValueError("子任务审批决定无效。")
            try:
                await notify(DelegationUpdate("running", "运行中"))
                state = await decide_approval(details["token"], choice)
            except StaleApprovalError:
                continue
        return state

    return await supervise(run_child, save_stop, notify, timeout, control)
