"""临时会话存储，复用日志校验和会话操作，记录保留在内存中。"""

import json
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from threading import Lock
from time import time_ns
from uuid import uuid4

from .session import SessionStore


class MemorySessionStore(SessionStore):
    def __init__(self, root=".agent-sessions"):
        super().__init__(root)
        self._logs = {}
        self._times = {}
        self._locks = {}
        self._guard = Lock()

    def _publish(self, session_id, content):
        records = [json.loads(line) for line in content.splitlines()]
        self._parse(session_id, content)
        with self._guard:
            if session_id in self._logs:
                raise FileExistsError("临时会话 ID 已存在。")
            self._logs[session_id] = records
            self._times[session_id] = time_ns()

    def new_session(self, task, *, workspace=None, workspace_files=False, images=None):
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task 必须是非空字符串。")
        session_id = uuid4().hex
        header = {"version": 2, "session_id": session_id, "task": task}
        if workspace_files:
            header["workspace_files"] = True
        if images:
            from .images import validate_image_records
            validate_image_records(images)
            header["images"] = images
        if workspace is not None:
            header["workspace"] = str(Path(workspace).resolve())
        self._publish(session_id, (json.dumps(header, ensure_ascii=False) + "\n").encode("utf-8"))
        return session_id

    def _records(self, session_id, valid_end=0):
        self._path(session_id)
        with self._guard:
            if session_id not in self._logs:
                raise FileNotFoundError(f"临时会话不存在：{session_id}")
            return deepcopy(self._logs[session_id])

    def _read(self, session_id):
        records = self._records(session_id)
        data = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
        return self._parse(session_id, data)

    def _append_record(self, session_id, valid_end, record):
        with self._guard:
            self._logs[session_id].append(deepcopy(record))
            self._times[session_id] = time_ns()

    def _modified_ns(self, session_id):
        with self._guard:
            return self._times[session_id]

    def list_sessions(self):
        with self._guard:
            return sorted(self._logs)

    @contextmanager
    def claim(self, session_id):
        self._path(session_id)
        with self._guard:
            if session_id not in self._logs:
                raise FileNotFoundError(f"临时会话不存在：{session_id}")
            lock = self._locks.setdefault(session_id, Lock())
        if not lock.acquire(blocking=False):
            raise RuntimeError("会话正在另一个任务中运行。")
        try:
            yield
        finally:
            lock.release()
