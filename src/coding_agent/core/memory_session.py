"""临时会话存储，复用日志校验和会话操作，记录保留在内存中。"""

from io import BytesIO
from contextlib import contextmanager
from threading import Lock
from time import time_ns

from .session import SessionStore, _jsonl


class MemorySessionStore(SessionStore):
    def __init__(self, root=".agent-sessions"):
        super().__init__(root)
        self._logs = {}
        self._security = {}
        self._plugin_state = {}
        self._times = {}
        self._locks = {}
        self._guard = Lock()

    def _publish(self, session_id, content):
        self._parse(session_id, content)
        with self._guard:
            if session_id in self._logs:
                raise FileExistsError("临时会话 ID 已存在。")
            self._logs[session_id] = bytearray(content)
            self._times[session_id] = time_ns()

    _create = _publish

    def _open_log(self, session_id):
        self._path(session_id)
        with self._guard:
            if session_id not in self._logs:
                raise FileNotFoundError(f"临时会话不存在：{session_id}")
            return BytesIO(self._logs[session_id])

    def _append_record(self, session_id, valid_end, record):
        data = _jsonl([record])
        with self._guard:
            self._logs[session_id].extend(data)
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
            from ..plugin_runtime.storage import session_state
            with session_state(self.root, session_id, self._plugin_state):
                yield
        finally:
            lock.release()
