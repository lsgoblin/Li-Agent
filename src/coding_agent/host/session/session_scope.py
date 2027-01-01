"""已持锁会话的身份与临时键值空间。绑定本身不授予读写权限。"""

from contextlib import contextmanager
from contextvars import ContextVar


_session = ContextVar("claimed_session", default=None)


@contextmanager
def session_state(root, session_id, memory=None):
    """仅在持锁期间发布绑定。退出时同时撤销子任务继承的上下文副本。"""
    binding = [root, session_id, memory]
    token = _session.set(binding)
    try:
        yield
    finally:
        binding.clear()
        _session.reset(token)


def current_session():
    binding = _session.get()
    if not binding:
        raise PermissionError("当前未绑定会话")
    return tuple(binding)


def claim_active():
    """Capture one lease, not just the session ID, which can be reopened."""
    binding = _session.get()
    if not binding:
        raise PermissionError("当前未绑定会话")
    return lambda: bool(binding) and _session.get() is binding
