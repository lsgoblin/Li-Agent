"""把循环可调用的工具绑定到当前会话已写入的请求批次。"""

import asyncio
from copy import deepcopy
from dataclasses import replace
from functools import partial
import json

from agent_core.loop import resolve_tool, tool_message
from agent_core.state import AgentState, PROTECTED_STOPS
from agent_core.tools import ToolPersistenceError, ToolRegistry, ToolResult, current_tool_call_id

from coding_agent.host.disk import run_disk


async def _unavailable(**kwargs):
    raise PermissionError("当前没有已记录的工具请求")


class LoggedTools:
    """执行表只属于本次 run_turn，预检表不参与绑定。"""

    def __init__(self, tools: ToolRegistry, initial: AgentState, store, prepare):
        self._session = initial.session_id
        self._saved = len(initial.messages)
        self._store = store
        self._prepare = prepare
        self._tools = [(tool, tool.execute) for tool in tools]
        self._registry = tools
        self._bindings = {}
        self._running = set()
        self._batch = None
        self._confirmed = None
        self._blocked = False
        self._closed = False
        self._stop = initial.stop_reason if initial.stop_reason in PROTECTED_STOPS else ""
        self._revoke()

    def _revoke(self):
        self._bindings.clear()
        for tool, _ in self._tools:
            tool.execute = _unavailable

    def check_ready(self):
        if self._closed or self._blocked or self._batch is not None:
            raise ToolPersistenceError("工具批次尚未确认或执行已结束")
        if self._stop:
            raise PermissionError("不可绕过受保护的暂停")

    def check_return(self, state):
        if self._blocked or self._batch is not None:
            raise ToolPersistenceError("循环退出时工具批次尚未确认")
        if (state.session_id != self._session
                or self._stop and state.stop_reason != self._stop
                or self._confirmed is not None and self._confirmed != self._identity(state)
                or any(m.get("tool_calls") or m.get("role") == "tool" for m in state.messages[self._saved:])):
            raise ToolPersistenceError("循环返回状态与检查点不一致")

    @staticmethod
    def _identity(state):
        return state.session_id, state.step, state.finished, state.stop_reason, len(state.messages)

    async def begin(self, state: AgentState):
        self.check_ready()
        if state.session_id != self._session or state.finished or state.stop_reason:
            raise PermissionError("会话或运行状态不允许开始工具批次")
        # 跨线程写入时固定本批内容，循环随后对消息的修改不能更换执行参数。
        snapshot = replace(state, messages=[*state.messages[:-1], deepcopy(state.messages[-1])])
        self._blocked = True
        await self._write(self._store.begin_tools, snapshot)
        self._batch = snapshot
        self._calls = {}
        self._results = {}
        self._approval = None
        self._invalid = set()
        self._parallel = set()
        for call in snapshot.messages[-1]["tool_calls"]:
            key, fn = call["id"], call["function"]
            try:
                arguments = json.loads(fn["arguments"])
                tool = resolve_tool(self._registry, fn["name"], arguments)
            except Exception as exc:
                self._invalid.add(key)
                self._results[key] = tool_message(key, ToolResult(False, f"{type(exc).__name__}: {exc}"))
            else:
                self._calls[key] = tool, arguments
                if tool.parallel_safe is True and not tool.supports_updates:
                    self._parallel.add(key)
        for tool, execute in self._tools:
            tool.execute = self._bind()
            self._bindings[tool.execute] = tool, execute
        self._blocked = False

    def _bind(self):
        # 每批换入口。旧回调即使遇到同名、同参数和同 ID 的新请求也不可复用。
        async def bound(*, on_update=None, **kwargs):
            invoke = await self._reserve(bound, kwargs, prepare=False)
            return await invoke(on_update=on_update)
        return bound

    async def prepare(self, bound, arguments):
        return await self._reserve(bound, arguments, prepare=True)

    async def _reserve(self, bound, arguments, *, prepare):
        key = current_tool_call_id.get(None)
        if bound not in self._bindings or key not in self._calls or self._approval:
            raise PermissionError("调用不属于当前批次或已使用")
        tool, execute = self._bindings[bound]
        expected, saved = self._calls[key]
        # Python 的 True == 1，按 JSON 值比较并且只执行记录里的参数。
        if tool is not expected or json.dumps(arguments, sort_keys=True) != json.dumps(saved, sort_keys=True):
            raise PermissionError("工具或参数与执行前记录不符")
        # 只有可并行工具可以越过尚未完成的同类请求。尤其不能抢在待审批操作前写文件。
        for prior in self._batch.messages[-1]["tool_calls"]:
            earlier = prior["id"]
            if earlier == key:
                break
            if earlier not in self._results and not {earlier, key} <= self._parallel:
                raise PermissionError("前序工具尚未完成")
        del self._calls[key]
        consumed = False
        if prepare:
            try:
                checked = await self._prepare(execute, saved)
            except ToolPersistenceError:
                self._revoke()
                raise
            except Exception as exc:
                self._results[key] = tool_message(key, ToolResult(False, f"{type(exc).__name__}: {exc}"))
                raise
            if checked is None:
                self._results[key] = tool_message(key, ToolResult(False, "宿主或插件安全策略拒绝执行"))
                return None
        else:
            checked = partial(execute, **saved)

        async def invoke(*, on_update=None):
            nonlocal consumed
            if (consumed or bound not in self._bindings or self._approval
                    or key != current_tool_call_id.get(None)):
                raise PermissionError("工具调用已失效或标识不匹配")
            consumed = True
            task = asyncio.current_task()
            self._running.add(task)
            try:
                result = await checked() if on_update is None else await checked(on_update=on_update)
            except ToolPersistenceError:
                self._revoke()
                raise
            except Exception as exc:
                result = ToolResult(False, f"{type(exc).__name__}: {exc}")
            finally:
                self._running.discard(task)
            self._results[key] = deepcopy(tool_message(key, result))
            if result.meta.get("requires_approval"):
                self._approval = key
            return result
        return invoke

    def _validate(self, state):
        if self._closed or self._blocked or self._running or state.session_id != self._session:
            raise ToolPersistenceError("会话不匹配或工具仍在执行")
        if self._stop and state.stop_reason != self._stop:
            raise ToolPersistenceError("不可绕过受保护的暂停")
        added = state.messages[self._saved:]
        if self._batch is None:
            if any(m.get("tool_calls") or m.get("role") == "tool" for m in added):
                raise ToolPersistenceError("缺少工具执行前记录")
            return
        assistant = self._batch.messages[-1]
        calls = assistant["tool_calls"]
        if (state.finished or state.step != self._batch.step or len(added) != 1 + len(calls)
                or added[0] != assistant or bool(self._approval) != (state.stop_reason == "requires_approval")):
            raise ToolPersistenceError("工具批次或审批状态与执行前记录不符")
        paused = False
        for call, message in zip(calls, added[1:]):
            key = call["id"]
            expected = self._results.get(key)
            if paused or state.stop_reason == "no_progress" and (key in self._calls or key in self._invalid):
                skipped = tool_message(key, ToolResult(False, f"调用未执行：运行已停止（{state.stop_reason}）。"))
                if paused or message == skipped:
                    expected = skipped
            if expected and expected.get("approval_required"):
                paused = True
                message = message.copy()
                if "approval_created_ns" not in message:
                    raise ToolPersistenceError("缺少审批时间")
                del message["approval_created_ns"]
            if expected != message:
                raise ToolPersistenceError("工具结果缺失、顺序错误或与实际执行不符")

    async def _write(self, operation, snapshot):
        task = asyncio.current_task()
        self._running.add(task)
        try:
            await run_disk(operation, self._session, snapshot)
        finally:
            self._running.discard(task)

    async def checkpoint(self, state: AgentState):
        self._revoke()
        self._validate(state)
        snapshot = replace(state, messages=[*state.messages[:self._saved], *deepcopy(state.messages[self._saved:])])
        self._blocked = True
        try:
            await self._write(self._store.append_step, snapshot)
        except asyncio.CancelledError:
            # 请求前取消允许默认循环在 finally 记录停止原因，执行后的写入不重试。
            if self._batch is None:
                self._blocked = False
            raise
        self._saved = len(snapshot.messages)
        self._stop = snapshot.stop_reason if snapshot.stop_reason in PROTECTED_STOPS else ""
        if self._batch is not None or self._confirmed is not None:
            self._confirmed = self._identity(snapshot)
        self._batch = None
        self._blocked = False

    async def close(self):
        self._closed = True
        self._revoke()
        tasks = tuple(self._running)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
