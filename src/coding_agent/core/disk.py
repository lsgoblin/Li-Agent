"""磁盘操作的取消等待与原子替换准备。"""

import asyncio
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


async def run_disk(function, *args, **kwargs):
    work = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        # 多次取消也不能让外层提前释放会话锁，线程仍可能正在写入。
        drained = asyncio.gather(work, return_exceptions=True)
        while not drained.done():
            try:
                await asyncio.shield(drained)
            except asyncio.CancelledError:
                continue
        raise


@contextmanager
def exclusive_file_lock(path: Path, busy_message: str):
    """保留锁文件，进程退出时由操作系统释放锁。"""
    with path.open("a+b") as lock:
        if lock.seek(0, os.SEEK_END) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(busy_message) from exc
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


@contextmanager
def open_for_archive_purge(path: Path):
    """在 Windows 上用同一文件句柄读取和标记删除，关闭句柄时生效。"""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.SetFileInformationByHandle.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    )
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    generic_read, delete = 0x80000000, 0x00010000
    share_read, open_existing, open_reparse_point = 1, 3, 0x00200000
    handle = kernel.CreateFileW(str(path), generic_read | delete, share_read,
                                None, open_existing, open_reparse_point, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise

    def mark_for_deletion() -> None:
        disposition = ctypes.c_ubyte(1)
        file_disposition_info = 4
        if not kernel.SetFileInformationByHandle(
            handle, file_disposition_info, ctypes.byref(disposition), ctypes.sizeof(disposition),
        ):
            raise ctypes.WinError(ctypes.get_last_error())

    with os.fdopen(descriptor, "rb") as file:
        yield file, mark_for_deletion


@contextmanager
def staged_write(target: Path, content: bytes):
    """在同一目录准备完整文件，交给调用方替换目标。"""
    path = None
    try:
        with NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as temporary:
            path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        yield path
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                if os.name != "nt":
                    raise
                # 复制原文件权限后，Windows 可能拒绝删除只读的临时文件。
                path.chmod(stat.S_IWRITE)
                path.unlink(missing_ok=True)
