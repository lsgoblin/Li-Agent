"""无需 CLI 的异步会话接口。"""

from __future__ import annotations

# Reject mixed roots before importing even the framework's initializer.
import sys
from pathlib import Path

if set(map(Path, sys.modules["coding_agent"].__path__)) != {Path(__file__).resolve().parent}:
    raise ValueError("coding_agent 安装来源冲突，请在独立环境安装单一版本")

import asyncio
import logging
from collections.abc import Callable, Coroutine
from copy import deepcopy
from dataclasses import replace
from inspect import isawaitable
from typing import Any

from agent_core.events import EventHook, RunEvent
from agent_core.state import AgentState

from coding_agent.host.runtime import resume_task, run_task, submit_turn
from coding_agent.host.config import Config
from coding_agent.host.services import open_store
from coding_agent.plugin_runtime.profile import HarnessProfile, Service

__all__ = ["AgentSession", "AgentState", "Config", "RunEvent", "HarnessProfile", "Service"]


class _CreatingStore:
    """Keep the ID even when cancellation lands during a provider's new_session."""

    def __init__(self, store):
        self._store = store
        self.session_id: str | None = None

    def __getattr__(self, name):
        return getattr(self._store, name)

    def new_session(self, task: str, **options) -> str:
        # 记录已安全写入的 ID，即使应用还未发出 run_start 就收到取消。
        session_id = self._store.new_session(task, **options)
        self.session_id = session_id
        return session_id


class AgentSession:
    """在同一 asyncio 事件循环上使用的持久会话句柄。"""

    def __init__(self, config: Config, *, session_id: str | None = None, preset: str | None = None,
                 store=None) -> None:
        self._config = config if preset is None else replace(config, preset=preset)
        self._store = _CreatingStore(open_store(self._config, store))
        self._session_id = session_id
        self._run_task: asyncio.Task[AgentState] | None = None
        self._subscriptions: dict[object, EventHook] = {}

    @property
    def session_id(self) -> str | None:
        return self._session_id

    def subscribe(self, callback: EventHook) -> Callable[[], None]:
        """按顺序接收后续事件，返回可重复调用的退订函数。"""
        if not callable(callback):
            raise TypeError("事件订阅需要可调用的回调。")
        key = object()
        self._subscriptions[key] = callback

        def unsubscribe() -> None:
            self._subscriptions.pop(key, None)

        return unsubscribe

    async def submit(self, message: str) -> AgentState:
        """首次提交时创建会话，否则按应用规则追加一轮。"""
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message 必须是非空字符串。")
        if self._session_id is not None:
            return await self._run(submit_turn, self._session_id, message)
        return await self._run(run_task, message)

    async def resume(self) -> AgentState:
        """按应用恢复规则加载并继续已绑定的会话。"""
        if self._session_id is None:
            raise ValueError("请先提交任务创建会话，或在构造时提供 session_id。")
        return await self._run(resume_task, self._session_id)

    def cancel(self) -> bool:
        """请求取消本句柄的运行；等待原 submit 或 resume 可确认收尾。"""
        task = self._run_task
        if task is None or task.done() or task.cancelling():
            return False
        return task.cancel()

    async def _run(self, operation: Callable[..., Coroutine[Any, Any, AgentState]],
                   *args: str) -> AgentState:
        if self._run_task is not None:
            raise RuntimeError("此 SDK 会话已有活动运行。")
        task = self._run_task = asyncio.create_task(
            operation(*args, self._config, store=self._store, on_event=self._publish)
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self.cancel()
            # 只向应用发送一次取消，避免重复取消打断在途落盘和锁释放。
            while not task.done():
                try:
                    await asyncio.wait({task})
                except asyncio.CancelledError:
                    pass
            if not task.cancelled():
                task.result()
            raise
        finally:
            if self._store.session_id is not None:
                self._session_id = self._store.session_id
            self._run_task = None

    async def _publish(self, event: RunEvent) -> None:
        if event.kind == "run_start":
            self._session_id = event.session_id
        for key, callback in tuple(self._subscriptions.items()):
            try:
                result = callback(replace(event, data=deepcopy(event.data)))
                if isawaitable(result):
                    await result
            except Exception as exc:
                self._subscriptions.pop(key, None)
                logging.getLogger(__name__).warning("SDK 事件订阅已停用：%s", type(exc).__name__)
