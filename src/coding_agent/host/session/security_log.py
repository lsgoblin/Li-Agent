"""父子会话共用的安全账本。磁盘提交在同一文件锁内完成验签、更新和原子替换。"""

import hmac
import json
import os
from pathlib import Path
import stat
from threading import Lock

from coding_agent.host.disk import exclusive_file_lock, staged_write


_guard = Lock()


def empty_ledger():
    return {"model": 0, "tool": 0, "events": []}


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


def disk_transaction(root: Path, family: str, update):
    """family 由会话后端校验。进程内串行，跨进程通过专用锁排他访问。"""
    with _guard:
        path = root / f"{family}.security.json"
        lock = path.with_suffix(".lock")
        if root.resolve() != root or any(
            p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1))
            for p in (path, lock)
        ):
            raise ValueError("安全记录路径异常")
        with exclusive_file_lock(lock, "安全记录忙"):
            state = empty_ledger()
            key = _audit_key()
            if path.exists():
                with path.open("rb") as stream:
                    data = stream.read(2_000_001)
                if len(data) > 2_000_000:
                    raise ValueError("安全记录超限")
                state = json.loads(data)
                tag = state.pop("hmac", None) if isinstance(state, dict) else None
                if key is not None or tag is not None:
                    if (not key or not isinstance(tag, str) or not tag.isascii()
                            or not hmac.compare_digest(_tag(key, family, state), tag)):
                        raise ValueError("安全记录认证失败，请核实文件与密钥。")
            if update is None:
                return state
            result = update(state)
            if key is not None:
                state["hmac"] = _tag(key, family, state)
            with staged_write(path, json.dumps(state, separators=(",", ":")).encode()) as temp:
                os.replace(temp, path)
            return result
