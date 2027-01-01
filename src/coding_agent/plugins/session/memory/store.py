"""临时会话存储，复用日志校验和会话操作，记录保留在内存中。"""

from copy import deepcopy
from io import BytesIO
from contextlib import contextmanager
from threading import Lock
from time import time_ns

from coding_agent.host.session import security_log, session_log
from coding_agent.host.session.store import SessionStore
from coding_agent.host.session.session_scope import session_state


class MemorySessionStore(SessionStore):
    def __init__(self, root=".agent-sessions"):
        super().__init__(root)
        self._logs = {}
        self._security = {}
        self._session_values = {}
        self._times = {}
        self._locks = {}
        self._guard = Lock()

    def security_transaction(self, family: str, update=None):
        """与磁盘账本一样，更新失败不提交，回调保留的引用不能修改已提交值。"""
        self._path(family)
        with self._guard:
            state = deepcopy(self._security[family]) if family in self._security else security_log.empty_ledger()
            if update is None:
                return state
            result = update(state)
            self._security[family] = deepcopy(state)
            return result

    def _publish(self, session_id, content):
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
        data = session_log.encode([record])
        with self._guard:
            # 与磁盘后端一致，保留所有完整记录，只覆盖未写完的尾行。
            log = self._logs[session_id]
            if not 0 <= valid_end <= len(log) or log.find(b"\n", valid_end) != -1:
                raise RuntimeError("追加前会话日志已变化。")
            log[valid_end:] = data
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
            with session_state(self.root, session_id, self._session_values):
                yield
        finally:
            lock.release()
