"""临时会话存储，复用日志校验和会话操作，记录保留在内存中。"""

import json
from contextlib import contextmanager
from copy import deepcopy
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

    def new_session(self, task, *, workspace=None, workspace_files=False, images=None, initial_model=None,
                    delegated_from=None):
        session_id = uuid4().hex
        data = self._initial_content(session_id, task, workspace, workspace_files, images, initial_model, delegated_from)
        self._publish(session_id, data)
        return session_id

    def _read_records(self, session_id):
        self._path(session_id)
        with self._guard:
            if session_id not in self._logs:
                raise FileNotFoundError(f"临时会话不存在：{session_id}")
            records = deepcopy(self._logs[session_id])
        data = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
        return self._parse(session_id, data), records

    def _read(self, session_id):
        return self._read_records(session_id)[0]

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
