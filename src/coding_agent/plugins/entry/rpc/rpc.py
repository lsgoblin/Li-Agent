"""本地持续连接 RPC：stdin/stdout 上的 UTF-8 JSONL 请求、响应与运行事件。

协议要点：
- 一行一个 JSON 对象，只用 LF 分隔；接受并去掉行尾 ``\\r``。
- 请求带可选 ``id``；响应回显同一 ``id`` 并按 ``type: "response"`` 区分。
- 运行事件沿用 ``RunEvent`` 记录（``version``/``kind``/``run_id``/``sequence``/
  ``session_id``/``step``/``data``），额外加 ``type: "event"``。
- 事件可与响应交错；客户端按 ``type`` 与 ``id`` 关联。
- 一条连接同时最多一个活动运行；``submit`` 在运行通过预检后返回，事件随后异步推送。
- ``submit`` 续接同一会话的下一轮；``new`` 在空闲时启动独立的新会话/新任务
  （新 ``session_id``/``run_id``），不重放被取消或待决的旧轮，也不绕过应用层守卫。
- 复用应用入口（``run_task`` / ``submit_turn``）、会话锁、取消与既有审批/信任语义，
  不复制 Agent 循环。
- stdout 断开（可观察写失败）时取消运行并按既有机制收尾、保存，进程稳定退出 2；
  仅 EOF（无写失败）时正常退出 0。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from typing import Any

from agent_core.events import RunEvent
from coding_agent.host.runtime import run_task, submit_turn
from coding_agent.host.config import Config
from coding_agent.host.services import open_store
from coding_agent.host.session.export import known_keys, redact
from coding_agent.host.console.delta_guard import DeltaGuard

from coding_agent.host.console.json_events import _FIXED_STOP_REASONS, encode_line, event_record, neutralize_broken_stdout

# 可识别的命令；其余按未知命令返回错误。
MAX_REQUEST = 1024 * 1024
COMMANDS = frozenset(
    {"submit", "new", "stop", "status", "subscribe", "unsubscribe", "shutdown"}
)


def _unique_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate")
    return value


class _OutputClosed(Exception):
    """stdout 已断开，无法继续写协议记录。"""


class _Writer:
    """严格 UTF-8 JSONL 输出：每条记录一行，写入后立即刷新。"""

    def __init__(self, stream) -> None:
        self._stream = stream
        self.closed = False

    def write(self, record: dict[str, Any]) -> None:
        if self.closed:
            raise _OutputClosed()
        data = (encode_line(record) + "\n").encode("utf-8")
        try:
            self._stream.write(data)
            self._stream.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            self.closed = True
            # 复用 06：把已断开的 stdout 指向空设备，避免解释器退出刷新覆盖退出码。
            neutralize_broken_stdout(self._stream)
            raise _OutputClosed() from exc


@dataclass
class _Run:
    task: asyncio.Task | None = None
    run_id: str | None = None
    session_id: str | None = None


class RpcServer:
    """单连接 RPC 会话；负责解析命令、驱动运行并输出响应与事件。"""

    def __init__(self, config: Config, *, stdin=None, stdout=None, transport_secrets=()) -> None:
        self.config = config
        self._store = open_store(config)
        self._stdin = stdin
        self._stdout = stdout
        self._writer = None
        self._secrets = (config.api_key, config.api_key.strip(), *known_keys(config),
                         *Config.export_secrets_from_env(), *transport_secrets)
        self._guard = DeltaGuard(self._secrets)
        self.subscribed = True
        self.session_id: str | None = None
        self.previous_session_id: str | None = None
        self.last_state = None
        self._run: _Run | None = None
        self._last_run_id: str | None = None
        self._last_end: dict[str, Any] | None = None
        self._output_failed = False
        self._stop_event: asyncio.Event | None = None

    # ---- 协议输出 ----

    def _mark_output_failed(self) -> None:
        """记录写失败并唤醒等待输入的读取循环，使服务能主动收尾退出。"""
        self._output_failed = True
        if self._stop_event is not None:
            self._stop_event.set()

    def _send(self, record: dict[str, Any]) -> None:
        assert self._writer is not None
        self._writer.write(record)

    def _respond(self, request_id, command: str, *, success: bool,
                 data: dict[str, Any] | None = None, error: str | None = None) -> None:
        record: dict[str, Any] = {"type": "response", "command": command, "success": success}
        if request_id is not None:
            record["id"] = redact(request_id, self._secrets)
        if data is not None:
            safe = data.copy()
            for field in ("workspace", "model", "stop_reason"):
                if field in data and not (field == "stop_reason" and data[field] in _FIXED_STOP_REASONS):
                    safe[field] = redact(data[field], self._secrets)
            record["data"] = safe
        if error is not None:
            if command not in COMMANDS and command != "parse":
                record["command"] = redact(command, self._secrets)
            record["error"] = redact(error, self._secrets)
        try:
            self._send(record)
        except _OutputClosed:
            self._mark_output_failed()
            raise

    def _emit(self, event: RunEvent) -> None:
        if not self.subscribed or self._output_failed:
            return
        try:
            for safe in self._guard.feed(event):
                self._send({"type": "event", **event_record(safe, self._secrets)})
        except _OutputClosed:
            # 输出失败不打断运行；唤醒读取循环，由 serve 取消运行并按既有机制保存。
            self._mark_output_failed()

    def _event_handler(self, started: dict[str, Any], gate: asyncio.Event):
        def handle(event: RunEvent) -> None:
            if event.kind == "run_start":
                started["ok"] = True
                started["run_id"] = event.run_id
                started["session_id"] = event.session_id
                self._last_run_id = event.run_id
                # 运行一开始就绑定会话，后续同一连接的提交据此续接。
                self.session_id = event.session_id
                if self._run is not None:
                    self._run.run_id = event.run_id
                    self._run.session_id = event.session_id
                gate.set()
            elif event.kind == "run_end":
                self._last_end = {
                    "stop_reason": event.data.get("stop_reason"),
                    "finished": event.data.get("finished"),
                    "persisted": event.data.get("persisted"),
                    "step": event.step,
                    "tokens_in": event.data.get("tokens_in"),
                    "tokens_out": event.data.get("tokens_out"),
                }
            self._emit(event)

        return handle

    # ---- 命令处理 ----

    async def _dispatch(self, request: dict[str, Any]) -> bool:
        request_id = request.get("id")
        command = request.get("type")
        if request_id is not None and (type(request_id) not in (int, str)
                                       or len(str(request_id)) > 256):
            self._respond(None, "parse", success=False, error="请求 id 必须是短字符串或整数。")
            return False
        if not isinstance(command, str) or not command:
            self._respond(request_id, "parse", success=False, error="缺少字符串字段 type。")
            return False
        if command not in COMMANDS:
            self._respond(request_id, "[REDACTED]", success=False, error="未知命令 [REDACTED]。")
            return False
        fields = {"id", "type"}
        if command in {"new", "submit"}:
            # Compatibility only. A message cannot change either host setting.
            fields.update(("message", "permissions", "approval_policy"))
        if set(request) - fields:
            self._respond(request_id, command, success=False, error="请求包含未授权字段。")
            return False
        if command == "submit":
            await self._submit(request_id, request)
        elif command == "new":
            await self._submit(request_id, request, fresh=True, command="new")
        elif command == "stop":
            await self._stop(request_id)
        elif command == "status":
            self._respond(request_id, "status", success=True, data=self._status_data())
        elif command == "subscribe":
            self.subscribed = True
            self._respond(request_id, "subscribe", success=True, data=self._status_data())
        elif command == "unsubscribe":
            self._guard.reset()
            self.subscribed = False
            self._respond(request_id, "unsubscribe", success=True, data={"subscribed": False})
        elif command == "shutdown":
            await self._shutdown(request_id, command="shutdown", respond=True)
            return True
        return False

    async def _submit(self, request_id, request: dict[str, Any], *,
                      fresh: bool = False, command: str = "submit") -> None:
        if self._run is not None and self._run.task is not None and not self._run.task.done():
            self._respond(request_id, command, success=False, error="当前运行尚未结束。",
                          data={"busy": True})
            return
        message = request.get("message")
        if not isinstance(message, str) or not message.strip():
            self._respond(request_id, command, success=False, error="message 必须是非空字符串。")
            return
        old_session = self.session_id
        started: dict[str, Any] = {"ok": False, "run_id": None, "session_id": None}
        gate = asyncio.Event()
        failure: dict[str, Any] = {}
        handler = self._event_handler(started, gate)

        async def drive():
            try:
                if fresh or old_session is None:
                    state = await run_task(message, self.config, store=self._store, on_event=handler)
                else:
                    state = await submit_turn(old_session, message, self.config, store=self._store, on_event=handler)
                if not started["ok"]:
                    raise RuntimeError("循环未报告 run_start，未绑定新会话。")
                if state.session_id != started["session_id"]:
                    raise RuntimeError("循环返回的会话与 run_start 不匹配。")
                self.last_state = state
                self.session_id = state.session_id
                return state
            except asyncio.CancelledError:
                failure["exc"] = asyncio.CancelledError()
                if not started["ok"]:
                    gate.set()
                raise
            except BaseException as exc:  # noqa: BLE001 - 记录预检失败后交给响应
                failure["exc"] = exc
                if not started["ok"]:
                    gate.set()
                raise

        run = _Run()
        run.task = asyncio.create_task(drive())
        run.task.add_done_callback(self._reap)
        self._run = run
        if not await self._until_stopped(gate.wait):
            return
        if failure and not started["ok"]:
            exc = failure["exc"]
            text = (str(exc).strip() if isinstance(exc, (ValueError, RuntimeError)) else "运行预检失败。")
            text = text or "运行预检失败。"
            self._respond(request_id, command, success=False, error=text)
            return
        if fresh:
            # 新会话已通过预检并开始；旧会话保持原样，仅作历史引用。
            self.previous_session_id = old_session
        self._respond(request_id, command, success=True,
                      data={"run_id": started["run_id"], "session_id": self.session_id})

    async def _cancel_run(self) -> bool:
        run = self._run
        if run is None or run.task is None or run.task.done():
            return False
        run.task.cancel()
        try:
            await run.task
        except (asyncio.CancelledError, Exception):
            pass
        return True

    async def _stop(self, request_id) -> None:
        if not await self._cancel_run():
            self._respond(request_id, "stop", success=True,
                          data={"stopped": False, "reason": "idle"})
            return
        self._respond(request_id, "stop", success=True, data={
            "stopped": True,
            "stop_reason": (self._last_end or {}).get("stop_reason"),
        })

    async def _shutdown(self, request_id, *, command: str, respond: bool) -> None:
        stopped = await self._cancel_run()
        if respond and not self._output_failed:
            self._respond(request_id, command, success=True, data={"stopped": stopped})

    def _status_data(self) -> dict[str, Any]:
        run = self._run
        busy = run is not None and run.task is not None and not run.task.done()
        data: dict[str, Any] = {
            "busy": busy,
            "subscribed": self.subscribed,
            "session_id": self.session_id,
            "previous_session_id": self.previous_session_id,
            "run_id": run.run_id if busy and run is not None else None,
            "last_run_id": self._last_run_id,
            "model": self.config.model,
            "workspace": self.config.workspace,
            "message_count": len(self.last_state.messages) if self.last_state is not None else 0,
        }
        if self.last_state is not None:
            state = self.last_state
            data.update(
                finished=state.finished,
                stop_reason=state.stop_reason,
                step=state.step,
                tokens_in=state.tokens_in,
                tokens_out=state.tokens_out,
            )
        elif self._last_end is not None:
            data.update(
                finished=self._last_end.get("finished"),
                stop_reason=self._last_end.get("stop_reason"),
                step=self._last_end.get("step"),
                tokens_in=self._last_end.get("tokens_in"),
                tokens_out=self._last_end.get("tokens_out"),
            )
        return data

    # ---- 主循环 ----

    def _reap(self, task: asyncio.Task) -> None:
        """消费后台运行的异常，避免未取回告警；错误已由响应或事件表达。"""
        if task.cancelled():
            return
        try:
            task.exception()
        except Exception:
            pass

    async def _handle_line(self, raw: bytes) -> bool:
        if len(raw) > MAX_REQUEST:
            self._respond(None, "parse", success=False, error="请求超过 1 MiB。")
            return False
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._respond(None, "parse", success=False, error="请求不是有效的 UTF-8。")
            return False
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        if not line.strip():
            return False
        try:
            request = json.loads(line, object_pairs_hook=_unique_fields)
            if isinstance(request, dict):
                for field in ("type", "message", "id"):
                    if isinstance(request.get(field), str):
                        request[field].encode("utf-8")
        except json.JSONDecodeError as exc:
            self._respond(None, "parse", success=False, error=f"JSON 解析失败：{exc.msg}。")
            return False
        except (ValueError, RecursionError):
            self._respond(None, "parse", success=False, error="JSON 数值或嵌套深度无效。")
            return False
        if not isinstance(request, dict):
            self._respond(None, "parse", success=False, error="请求必须是 JSON 对象。")
            return False
        return await self._dispatch(request)

    async def _until_stopped(self, operation):
        """等待读取或预检通知，连接结束时交由 serve 收尾运行。"""
        stop_event = self._stop_event
        if stop_event is None:
            return await operation()
        if stop_event.is_set():
            return None
        operation_task = asyncio.create_task(operation())
        stop_task = asyncio.create_task(stop_event.wait())
        try:
            done, _ = await asyncio.wait(
                {operation_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
            if operation_task in done:
                result = operation_task.result()
                if not stop_event.is_set():
                    return result
            return None
        finally:
            stop_task.cancel()
            if not operation_task.done():
                operation_task.cancel()

    async def _next_line(self, read_line) -> bytes:
        try:
            return await self._until_stopped(read_line) or b""
        except (OSError, ValueError):
            return b""

    async def _read_stdin(self) -> bytes:
        def read_frame():
            data = self._stdin.readline(MAX_REQUEST + 1)
            if len(data) > MAX_REQUEST:
                chunk = data
                while chunk and not chunk.endswith(b"\n"):
                    chunk = self._stdin.readline(MAX_REQUEST + 1)
            return data
        return await asyncio.to_thread(read_frame)

    async def serve(self, *, read_line=None, writer=None, stop_event: asyncio.Event | None = None) -> int:
        """读取一条连接直到 EOF、shutdown 或写失败；默认使用 stdio。"""
        self._writer = _Writer(self._stdout) if writer is None else writer
        read_line = self._read_stdin if read_line is None else read_line
        self._stop_event = stop_event if stop_event is not None else asyncio.Event()
        try:
            while True:
                raw = await self._next_line(read_line)
                if not raw or await self._handle_line(raw) or self._output_failed:
                    break
        except _OutputClosed:
            pass
        finally:
            await self._shutdown(None, command="close", respond=False)
        return 2 if self._output_failed else 0


def _note_output_failure() -> None:
    """尽力在 stderr 留一行诊断；stderr 也可能已断开。"""
    try:
        sys.stderr.write("RPC 输出失败，连接结束。\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def run_rpc(config: Config, *, stdin=None, stdout=None) -> int:
    """在 stdin/stdout 上运行本地持久 RPC，返回进程退出码。"""
    if stdin is None:
        stdin = sys.stdin.buffer if sys.stdin is not None else None
    if stdout is None:
        stdout = sys.stdout.buffer if sys.stdout is not None else None
    if stdin is None or stdout is None:
        raise ValueError("RPC 需要可读写的 stdin/stdout。")
    server = RpcServer(config, stdin=stdin, stdout=stdout)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        code = loop.run_until_complete(server.serve())
    finally:
        if not server._output_failed:
            loop.close()
    if server._output_failed:
        # stdout 已中和为空设备；此处直接以约定码退出，避免解释器收尾等待仍阻塞在
        # readline 的工作线程，也避免最终刷新失败把退出码改成 120。
        _note_output_failure()
        os._exit(2)
    return code
