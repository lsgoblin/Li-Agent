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
        await asyncio.gather(work, return_exceptions=True)
        raise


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
