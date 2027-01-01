"""不依赖终端、工具或模型的委派流程回归。"""

import asyncio

import pytest

from agent_core.state import AgentState
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.plugins.subagent.api import run_delegation


async def test_expired_approval_requires_a_new_choice():
    updates, decisions = [], []
    requests = iter([("old", "approve"), ("new", "reject")])

    async def start():
        return AgentState(stop_reason="requires_approval")

    async def details():
        token, choice = next(requests)
        return {"token": token, "choice": choice}

    async def choose(request):
        return request["choice"]

    async def decide(token, choice):
        decisions.append((token, choice))
        if token == "old":
            raise StaleApprovalError("expired")
        return AgentState(finished=True, stop_reason="done", messages=[{"role": "assistant", "content": "ok"}])

    async def notify(update):
        updates.append(update.status)

    result = await run_delegation(
        start=start, approval_details=details, choose_approval=choose, decide_approval=decide,
        save_stop=lambda: pytest.fail("完成任务不应取消"), notify=notify, timeout=5,
    )
    assert (result.status, result.detail) == ("done", "ok")
    assert decisions == [("old", "approve"), ("new", "reject")]
    assert updates == ["waiting_approval", "running"] * 2


async def test_repeated_cancellation_waits_for_one_cleanup():
    running, stopping, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    saved, updates = [], []

    async def start():
        running.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopping.set()
            await release.wait()
            saved.append("child")

    async def notify(update):
        updates.append(update.status)

    async def unexpected(*args):
        pytest.fail("没有审批请求")

    def save_stop():
        saved.append("stop")
        return ""

    async with asyncio.timeout(5):
        parent = asyncio.create_task(run_delegation(
            start=start, approval_details=unexpected, choose_approval=unexpected, decide_approval=unexpected,
            save_stop=save_stop, notify=notify, timeout=10,
        ))
        await running.wait()
        parent.cancel()
        await stopping.wait()
        parent.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await parent
    assert saved == ["child", "stop"]
    assert updates == ["cancelled"]
