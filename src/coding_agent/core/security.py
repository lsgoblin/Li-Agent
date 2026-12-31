"""按父会话串行预留额度。只记固定字段，不接收参数、模型内容或异常正文。"""

import asyncio
from contextlib import asynccontextmanager
import hmac
import json
from pathlib import Path
import stat
import logging
import os
import re
from threading import Lock
from time import monotonic, time_ns
from uuid import uuid4

from .disk import exclusive_file_lock, run_disk, staged_write

_guard = Lock()
_log = logging.getLogger(__name__)


def _empty():
    return {"model": 0, "tool": 0, "events": []}


def _account(state, now):
    """累计至少一项请求活跃的区间。重叠时间只算一次，空闲时钟不计。"""
    if state["running"]:
        if now < state["active_since_ns"]:
            raise ValueError("安全预算时钟回退")
        state["active_ns"] += now - state["active_since_ns"]
    state["active_since_ns"] = now


def _validate(state):
    from ..builtin.registry import TOOL_GROUPS
    if isinstance(state, dict) and "children" in state:
        children = state["children"]
        if not isinstance(children, dict) or any(
                not re.fullmatch("[0-9a-f]{32}", key) or not isinstance(value, dict)
                or set(value) != {"model", "tool"} or any(type(n) is not int or n < 0 for n in value.values())
                for key, value in children.items()):
            raise ValueError("子会话预算损坏")
    if isinstance(state, dict) and "running" in state:
        if (not isinstance(state["running"], dict)
                or any(not re.fullmatch("[0-9a-f]{32}", k) or type(v) is not bool
                       for k, v in state["running"].items())
                or any(type(state.get(k)) is not int or state[k] < 0 for k in ("active_ns", "active_since_ns"))):
            raise ValueError("安全预算损坏")
    if (not isinstance(state, dict) or set(state) - {"children"} not in (
            {"model", "tool", "events"},
            {"model", "tool", "events", "active_ns", "active_since_ns", "running"})
            or not isinstance(state["events"], list) or len(state["events"]) > 2048
            or any(type(state[k]) is not int or state[k] < 0 for k in ("model", "tool"))):
        raise ValueError("安全记录损坏")
    sources = {"model": {"main", "summary", "branch_summary", "effort"},
               "tool": {*TOOL_GROUPS, "approved_bash", "mcp", "extension"}}
    phases = {"proposed", "denied", "dispatch", "revoked", "pending", "success", "failure", "unknown",
              "stopped", "exhausted", "cleanup", "time_exhausted", "parallel_limit", "stop_cancelled", "time_cancelled"}
    for item in state["events"]:
        if (not isinstance(item, dict)
                or set(item) != {"time_ns", "session", "request", "kind", "source", "phase", "limit"}
                or type(item["time_ns"]) is not int
                or any(not isinstance(item[k], str) or not re.fullmatch("[0-9a-f]{32}", item[k])
                       for k in ("request", "session"))
                or (item["limit"] is not None and type(item["limit"]) is not int)
                or any(not isinstance(item[k], str) for k in ("kind", "source", "phase"))
                or item["source"] not in sources.get(item["kind"], ()) or item["phase"] not in phases):
            raise ValueError("安全记录损坏")


def _audit_key():
    """An optional private, host-managed key. Never read links or accept public files."""
    path = Path.home().resolve() / ".coding-agent/audit.key"
    if path.resolve() != path:
        raise ValueError("审计密钥路径异常")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or os.name != "posix"
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("审计密钥必须是当前用户独占的普通文件")
        key = stream.read(33)
        if len(key) != 32:
            raise ValueError("审计密钥必须为 32 字节")
        return key


def _tag(key, family, state):
    encoded = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
    return hmac.digest(key, b"li-agent/audit/v1/" + family.encode() + b"/" + encoded, "sha256").hex()


def _transaction(store, family, update=None):
    store._path(family)
    with _guard:
        if hasattr(store, "_security"):
            state = store._security.setdefault(family, _empty())
            if update:
                return update(state)
            return json.loads(json.dumps(state))
        root = store.root
        path = root / f"{family}.security.json"
        lock = path.with_suffix(".lock")
        if root.resolve() != root or any(
            p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1))
            for p in (path, lock)
        ):
            raise ValueError("安全记录路径异常")
        with exclusive_file_lock(lock, "安全记录忙"):
            state = _empty()
            key = _audit_key()
            if path.exists():
                with path.open("rb") as stream:
                    data = stream.read(2_000_001)
                if len(data) > 2_000_000:
                    raise ValueError("安全记录超限")
                state = json.loads(data)
                tag = state.pop("hmac", None) if isinstance(state, dict) else None
                _validate(state)
                if key is not None or tag is not None:
                    if (not key or not isinstance(tag, str) or not tag.isascii()
                            or not hmac.compare_digest(_tag(key, family, state), tag)):
                        raise ValueError("安全记录认证失败，请核实文件与密钥。")
            if update is None:
                return state
            result = update(state)
            _validate(state)
            if key is not None:
                state["hmac"] = _tag(key, family, state)
            with staged_write(path, json.dumps(state, separators=(",", ":")).encode()) as temp:
                os.replace(temp, path)
            return result


def security_report(store, session_id):
    """返回父子会话累计预留次数和最近 2048 条记录的独立副本。"""
    state = _transaction(store, store.delegated_from(session_id) or session_id)
    if "running" in state:
        if state["running"]:
            _account(state, time_ns())
        state["parallel"] = sum(state.pop("running").values())
        state.pop("active_since_ns")
    return state


class Security:
    def __init__(self, store, session_id, config):
        self.store = store
        self.session = session_id
        self.config = config
        self.limited = bool(config.max_active_seconds or config.max_parallel_calls)
        profile = config.child_profile
        self.child_limits = ({"model": profile.max_model_requests, "tool": profile.max_tool_calls}
                             if profile else {})
        self.enabled = bool(self.limited or config.security_audit or config.max_model_requests or config.max_tool_calls
                            or any(self.child_limits.values()))

    async def _update(self, update):
        def write():
            header = self.store.snapshot(self.session).header
            family = header.get("delegated_from") or self.session
            return _transaction(self.store, family, lambda state: update(state, "group_member" in header))

        try:
            return await run_disk(write)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            _log.error("安全记录写入失败，请检查目录权限、剩余空间及记录完整性。")
            raise PermissionError("安全记录不可用，禁止继续分发，请核对上次操作结果。") from None

    async def record(self, kind, source, phase, request=None):
        if not self.enabled:
            return None
        request = request or uuid4().hex
        await self._record(kind, source, phase, request)
        return request

    async def _record(self, kind, source, phase, request, *, reserve=False):
        from ..builtin.registry import TOOL_GROUPS
        if kind == "model" and source not in {"main", "summary", "branch_summary", "effort"}:
            source = "summary"
        if kind == "tool" and source not in TOOL_GROUPS and source != "approved_bash":
            source = "mcp" if source.startswith("mcp__") else "extension"
        limit = self.config.max_model_requests if kind == "model" else self.config.max_tool_calls

        def update(state, group_child):
            decision = phase
            deadline = None
            if phase == "dispatch":
                child_limit = self.child_limits.get(kind)
                child = state.get("children", {}).get(self.session)
                if self.config.execution_stopped(delegation_parent=self.session if source == "delegate_task" else None):
                    decision = "stopped"
                elif limit and state[kind] >= limit:
                    decision = "exhausted"
                elif child_limit and child and child[kind] >= child_limit:
                    decision = "exhausted"
                elif reserve:
                    if "running" not in state:
                        state.update(running={}, active_ns=0, active_since_ns=0)
                    _account(state, time_ns())
                    # 委派协调器负责等待子任务，不能占用子任务唯一的执行槽。
                    slot = source != "delegate_task"
                    seconds = self.config.max_active_seconds
                    parallel = self.config.max_parallel_calls
                    if seconds:
                        deadline = monotonic() + seconds - state["active_ns"] / 1e9
                    if deadline is not None and deadline <= monotonic():
                        decision = "time_exhausted"
                    elif parallel and slot and sum(state["running"].values()) >= parallel:
                        decision = "parallel_limit"
                    else:
                        state["running"][request] = slot
                if decision == "dispatch":
                    state[kind] += 1
                    if child_limit or group_child:
                        # 与共享计数在同一把锁中预留，跨轮累计，不依赖有限长度的事件窗口。
                        counts = state.setdefault("children", {}).setdefault(self.session, {"model": 0, "tool": 0})
                        counts[kind] += 1
            events = state["events"]
            events.append(dict(time_ns=time_ns(), session=self.session, request=request, kind=kind,
                               source=source, phase=decision, limit=limit))
            del events[:-2048]
            return decision, deadline

        decision, deadline = await self._update(update)
        errors = {
            "exhausted": "父子会话或角色累计调用预算已耗尽。",
            "stopped": "宿主已停用新请求。",
            "parallel_limit": "父子会话已达并发上限。",
            "time_exhausted": "父子会话累计运行时间已耗尽。",
        }
        if phase == "dispatch" and decision in errors:
            raise PermissionError(errors[decision])
        return deadline

    @asynccontextmanager
    async def guard(self, kind, source, request=None):
        """分发前预留，STOP 或超时沿用运行时的取消清理和未决保护。"""
        request = request or uuid4().hex
        owner = asyncio.current_task()
        reason = None
        watcher = None
        deadline = None

        def stopped():
            # 审批面板打开时子会话没有在途分发，由委派工具继续监听父级撤权。
            if kind == "tool" and source == "delegate_task":
                return self.config.execution_stopped(delegation_parent=self.session)
            return self.config.execution_stopped()

        async def watch():
            nonlocal reason
            while not owner.done() and not owner.cancelling():
                delay = min(.15, deadline - monotonic()) if deadline is not None else .15
                if delay > 0:
                    await asyncio.sleep(delay)
                if deadline is not None and monotonic() >= deadline:
                    cause = "time_cancelled"
                elif await run_disk(stopped):
                    cause = "stop_cancelled"
                else:
                    continue
                if not owner.cancelling() and owner.cancel(cause):
                    reason = cause
                return

        def release(state, _group_child):
            if request in state.get("running", {}):
                _account(state, time_ns())
                del state["running"][request]

        reserved = False
        try:
            if self.enabled:
                try:
                    deadline = await self._record(kind, source, "dispatch", request, reserve=self.limited)
                except asyncio.CancelledError:
                    # 线程可能已提交预留，按本次请求标识幂等释放。
                    reserved = self.limited
                    raise
                reserved = self.limited
            if await run_disk(stopped):
                await self.record(kind, source, "stopped", request)
                raise PermissionError("宿主已停用新请求。")
            if deadline is not None and monotonic() >= deadline:
                await self.record(kind, source, "time_exhausted", request)
                raise PermissionError("父子会话累计运行时间已耗尽。")
            watcher = asyncio.create_task(watch())
            yield request
        finally:
            try:
                if watcher is not None:
                    watcher.cancel()
                    await asyncio.gather(watcher, return_exceptions=True)
            finally:
                if reserved:
                    await self._update(release)
                if reason:
                    await self.record(kind, source, reason, request)
