"""Open canonical targets without following a replacement symlink on Linux."""

import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

from coding_agent.host.disk import staged_write


@contextmanager
def pinned_parent(target: Path, *, create=False):
    if sys.platform != "linux":
        if create:
            target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != target:
            raise ValueError("文件路径已变化。")
        yield target
        return

    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_PATH
    fd = os.open("/", flags)
    try:
        for part in target.parent.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, dir_fd=fd)
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield Path(f"/proc/self/fd/{fd}") / target.name
    finally:
        os.close(fd)


@contextmanager
def open_regular(target: Path, *, text=False):
    with pinned_parent(target) as path:
        def opener(name, flags):
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

        with open(path, "r" if text else "rb", encoding="utf-8-sig" if text else None, opener=opener) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != target:
                raise ValueError("只允许读取路径稳定、无硬链接的普通文件。")
            yield f
            if path.resolve() != target or not os.path.samestat(info, target.stat()):
                raise ValueError("读取期间目标已变化。")


def replace_file(target: Path, data: bytes, *, before=None):
    with pinned_parent(target, create=before is None) as path:
        try:
            info = path.lstat()
        except FileNotFoundError:
            info = None
        if info and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ValueError("禁止覆盖链接或特殊文件。")
        with staged_write(path, data) as temp:
            if info:
                if sys.platform == "linux":
                    fd = os.open(temp, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    try:
                        if os.fstat(fd).st_nlink != 1:
                            raise ValueError("临时文件链接异常。")
                        os.fchmod(fd, info.st_mode & 0o777)
                    finally:
                        os.close(fd)
                else:
                    temp.chmod(info.st_mode & 0o777)
            if before is not None:
                with open_regular(target) as current:
                    if current.read() != before:
                        raise ValueError("文件在编辑期间发生变化，请重新读取后再试。")
            if path.resolve() != target or (info and not os.path.samestat(info, path.lstat())):
                raise ValueError("写入期间目标已变化。")
            if info:
                os.replace(temp, path)
            else:
                # An intervening creator must never be overwritten.
                os.link(temp, path)
        return info is not None
