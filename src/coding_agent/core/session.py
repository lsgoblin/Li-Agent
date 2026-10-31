"""保存和加载完整状态快照；自动保存与恢复入口后续接入。"""

from __future__ import annotations

from dataclasses import asdict, fields
import json
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from agent_core.state import AgentState

from .context import group_messages


class SessionStore:
    def __init__(self, root: str | Path = ".agent-sessions") -> None:
        self.root = Path(root).resolve()

    def _path(self, session_id: str) -> Path:
        if (
            not isinstance(session_id, str)
            or re.fullmatch(r"[0-9a-f]{32}", session_id) is None
        ):
            raise ValueError("无效的 session_id。")
        path = self.root / f"{session_id}.jsonl"
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("会话路径超出存储目录。")
        return path

    @staticmethod
    def _state(data: dict[str, Any], task: str, session_id: str) -> AgentState:
        names = {item.name for item in fields(AgentState)}
        if not isinstance(data, dict) or set(data) != names:
            raise ValueError("会话快照字段不完整或不受支持。")
        state = AgentState(**data)
        for name in ("step", "tokens_in", "tokens_out", "summary_until"):
            value = getattr(state, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"无效的状态字段：{name}。")
        for name in ("stop_reason", "summary", "summary_error", "session_id"):
            if not isinstance(getattr(state, name), str):
                raise ValueError(f"无效的状态字段：{name}。")
        if type(state.finished) is not bool:
            raise ValueError("finished 必须是布尔值。")
        if (
            not isinstance(state.recent_actions, list)
            or any(not isinstance(item, str) for item in state.recent_actions)
        ):
            raise ValueError("无效的近期动作记录。")
        if (
            not isinstance(state.messages, list)
            or any(not isinstance(item, dict) for item in state.messages)
        ):
            raise ValueError("无效的消息历史。")
        groups = group_messages(state.messages)
        initial_task = next(
            (m.get("content") for m in state.messages if m.get("role") == "user"), None,
        )
        if initial_task != task:
            raise ValueError("快照的初始任务与会话不一致。")

        boundaries = {0}
        size = 0
        latest_start = 0
        for group in groups:
            if group[0]["role"] != "system":
                latest_start = size
            size += len(group)
            boundaries.add(size)
        if (
            state.summary_until not in boundaries
            or state.summary_until > latest_start
            or bool(state.summary) != bool(state.summary_until)
        ):
            raise ValueError("摘要覆盖范围必须保留最新完整消息组。")
        if state.session_id not in ("", session_id):
            raise ValueError("快照的会话 ID 不一致。")
        state.session_id = session_id
        return state

    @staticmethod
    def _extends(old: AgentState, new: AgentState) -> None:
        if (
            new.step < old.step
            or new.tokens_in < old.tokens_in
            or new.tokens_out < old.tokens_out
            or new.messages[:len(old.messages)] != old.messages
        ):
            raise ValueError("快照的步数、用量或完整历史发生倒退。")

    def _read(self, session_id: str) -> tuple[AgentState, int]:
        records = []
        valid_end = 0
        for line in self._path(session_id).read_bytes().splitlines(keepends=True):
            if not line.endswith(b"\n"):
                break
            records.append(json.loads(line.decode("utf-8")))
            valid_end += len(line)
        if not records or not isinstance(records[0], dict):
            raise ValueError("会话缺少完整头记录。")
        header = records[0]
        if (
            type(header.get("version")) is not int
            or header["version"] != 1
            or header.get("session_id") != session_id
            or not isinstance(header.get("task"), str)
            or not header["task"].strip()
        ):
            raise ValueError("会话头记录无效或版本不受支持。")

        task = header["task"]
        state = AgentState(
            messages=[{"role": "user", "content": task}], session_id=session_id,
        )
        for record in records[1:]:
            if not isinstance(record, dict) or set(record) != {"state"}:
                raise ValueError("无效的会话记录。")
            next_state = self._state(record["state"], task, session_id)
            self._extends(state, next_state)
            state = next_state
        return state, valid_end

    def new_session(self, task: str) -> str:
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task 必须是非空字符串。")
        self.root.mkdir(parents=True, exist_ok=True)
        session_id = uuid4().hex
        header = {"version": 1, "session_id": session_id, "task": task}
        data = (json.dumps(header, ensure_ascii=False) + "\n").encode("utf-8")
        with self._path(session_id).open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        return session_id

    def append_step(self, session_id: str, state: AgentState) -> None:
        old, valid_end = self._read(session_id)
        task = old.messages[0]["content"]
        checked = self._state(asdict(state), task, session_id)
        self._extends(old, checked)
        data = (
            json.dumps({"state": asdict(checked)}, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        # ponytail: 单进程完整快照；多进程加锁，长会话再做增量。
        with self._path(session_id).open("r+b") as file:
            file.seek(valid_end)
            file.truncate()
            file.write(data)
            file.flush()
            os.fsync(file.fileno())

    def load(self, session_id: str) -> AgentState:
        return self._read(session_id)[0]

    def list_sessions(self) -> list[str]:
        return sorted(
            path.stem for path in self.root.glob("*.jsonl")
            if path.is_file() and not path.is_symlink()
            and re.fullmatch(r"[0-9a-f]{32}", path.stem)
        )
