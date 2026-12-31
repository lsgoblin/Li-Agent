"""只保留前台运行期间的控制权。并行执行，串行确认成员结果。"""

import asyncio
from dataclasses import dataclass, field

from .rules import reconcile

_active = {}


@dataclass
class _Control:
    members: tuple
    running: dict = field(default_factory=dict)
    completed: dict = field(default_factory=dict)
    cancel: set = field(default_factory=set)
    reason: str = ""
    closing: bool = False
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    stopped: dict = field(default_factory=dict)
    closed: asyncio.Event = field(default_factory=asyncio.Event)

    def request(self, member=None):
        if member is None:
            self.reason = self.reason or "cancelled"
        else:
            self.cancel.add(member)
        self.changed.set()


def active_group(owner, parent, group_id):
    return _active.get((owner, parent, group_id))


async def stop_group(owner, parent, group_id, item_id=None):
    control = active_group(owner, parent, group_id)
    if not control or control.closing:
        return False
    member = None
    if item_id is not None:
        member = next((m for m in control.members if m.item_id == item_id), None)
        if not member or member in control.completed:
            return False
    done = control.closed if member is None else control.stopped.setdefault(member, asyncio.Event())
    control.request(member)
    await done.wait()
    return True


async def _schedule(control, capacity, execute, collect, deliver):
    running = control.running
    try:
        while True:
            control.changed.clear()
            limit, revoked = await capacity()
            if revoked:
                control.reason = "revoked"
            plan = reconcile(control.members, control.completed.values(), active=running, limit=limit,
                             cancel=control.cancel, cancel_all=bool(control.reason))
            if len(control.completed) == len(control.members):
                control.closing = True
                return await deliver(control.reason)
            for m in plan.stop:
                task = running.get(m)
                if task and not task.done() and not task.cancelling():
                    task.cancel()
            for m in plan.start:
                if not control.reason and m not in control.cancel:
                    running[m] = asyncio.create_task(execute(m))
            # 排队期间不占用工具或模型额度。耗尽后不再启动新成员。
            for m in control.members:
                if m in control.completed:
                    continue
                task = running.get(m)
                if task is not None:
                    if not task.done():
                        continue
                    del running[m]
                    response = None if task.cancelled() else task.result()
                    reason = "cancelled" if task.cancelled() else ""
                elif m in plan.stop or not limit:
                    response = None
                    reason = "cancelled" if m in plan.stop else "exhausted"
                else:
                    continue
                control.completed[m] = await collect(m, response, reason)
                if m in control.stopped:
                    control.stopped[m].set()
                control.changed.set()
            if running and not control.changed.is_set():
                wake = asyncio.create_task(control.changed.wait())
                try:
                    await asyncio.wait((*running.values(), wake), timeout=.15, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    wake.cancel()
                    await asyncio.gather(wake, return_exceptions=True)
    finally:
        for task in running.values():
            if not task.done() and not task.cancelling():
                task.cancel()
        await asyncio.gather(*running.values(), return_exceptions=True)


async def run_group(owner, parent, members, *, capacity, execute, collect, deliver):
    """父任务取消时仍等同一次清理结束，锁由调用方持有。"""
    members = tuple(members)
    reconcile(members)
    key = (owner, parent, members[0].group_id)
    if key in _active:
        raise RuntimeError("任务组已经在运行。")
    control = _active[key] = _Control(members)
    worker = asyncio.create_task(_schedule(control, capacity, execute, collect, deliver))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        control.request()
        drained = asyncio.gather(worker, return_exceptions=True)
        while not drained.done():
            try:
                await asyncio.shield(drained)
            except asyncio.CancelledError:
                continue
        raise
    finally:
        del _active[key]
        control.closed.set()
        for done in control.stopped.values():
            done.set()
