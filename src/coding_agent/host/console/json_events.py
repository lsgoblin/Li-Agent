"""非交互 JSONL 运行事件输出。"""

import errno
import json
import os
import stat
import sys
from contextlib import suppress
from dataclasses import asdict

import typer

from agent_core.events import RunEvent
from coding_agent.host.config import Config
from coding_agent.host.session.export import mcp_arguments, redact
from coding_agent.host.console.delta_guard import DeltaGuard


_FIXED_STOP_REASONS = frozenset({
    "approved", "cancelled", "context_overflow", "done", "interrupted_tools", "invalid_response",
    "max_steps", "model_empty_answer", "model_content_filter", "model_function_call", "model_length", "no_progress",
    "requires_approval", "steered",
})
_FIXED_RETRY_OUTCOMES = frozenset({"请求已恢复", "重试失败", "重试已取消"})


def _redact_data(value, secrets: tuple[str, ...]):
    if isinstance(value, dict):
        return {name: _redact_data(item, secrets) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_data(item, secrets) for item in value]
    return redact(value, secrets)


def event_record(event: RunEvent, secrets: tuple[str, ...]) -> dict:
    """把 RunEvent 转成稳定的 JSON 记录；CLI 与 RPC 共用同一载荷与脱敏规则。"""
    record = asdict(event)
    record["version"] = 1
    data = record["data"]
    safe = _redact_data(data, secrets)
    if (data.get("tool_name") or "").startswith("mcp__") and isinstance(data.get("arguments"), str):
        safe["arguments"] = mcp_arguments(data["arguments"], secrets)
    if event.kind in ("turn_end", "error", "run_end"):
        reason = data.get("stop_reason")
        if isinstance(reason, str) and reason in _FIXED_STOP_REASONS:
            safe["stop_reason"] = reason
    elif event.kind == "retry_end":
        outcome = data.get("outcome")
        if isinstance(outcome, str) and outcome in _FIXED_RETRY_OUTCOMES:
            safe["outcome"] = outcome
    record["data"] = safe
    return record


def encode_line(record: dict) -> str:
    """单行 UTF-8 JSON 文本；不写入换行，由调用方按 LF 记录边界输出。"""
    return json.dumps(record, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def neutralize_broken_stdout(stream=None) -> None:
    """写失败后把 stdout 描述符指向空设备。

    复用 06 的断管处理：避免解释器退出时再次刷新失败的缓冲，把预期退出码
    覆盖成 120。仅对管道生效，其他描述符保持原样。
    """
    target = stream if stream is not None else sys.stdout
    with suppress(OSError, ValueError, AttributeError):
        fd = target.fileno()
        if stat.S_ISFIFO(os.fstat(fd).st_mode):
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), fd)


class JsonEvents:
    def __init__(self, api_key: str) -> None:
        self.secrets = (api_key, api_key.strip(), *Config.export_secrets_from_env())
        self.ended = False
        self._guard = DeltaGuard(self.secrets)

    def __call__(self, event: RunEvent) -> None:
        for safe in self._guard.feed(event):
            self._write(safe)

    def _write(self, event: RunEvent) -> None:
        line = encode_line(event_record(event, self.secrets))
        try:
            typer.echo(line)
        except OSError as exc:
            # Windows 的断管也可能报 EINVAL。让退出时的缓冲刷新写入空设备，保留 CLI 退出码。
            if exc.errno == errno.EPIPE or (os.name == "nt" and exc.errno == errno.EINVAL):
                neutralize_broken_stdout()
            raise
        if event.kind == "run_end":
            self.ended = True

    def check_output(self) -> None:
        # 运行时停用失败的订阅者后会继续执行并保存会话，CLI 单独报告输出失败。
        if not self.ended:
            raise RuntimeError("JSON 事件输出失败，事件流不完整。")
