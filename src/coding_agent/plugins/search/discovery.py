"""在工作区内搜索内容、查找文件和浏览目录。"""

import asyncio
import os
import stat
import subprocess
from collections.abc import Callable
from fnmatch import fnmatchcase
from heapq import nsmallest
from pathlib import Path
from tempfile import TemporaryFile

from agent_core.tools import Tool, ToolResult
from coding_agent.host.settings import credential_env_names
from coding_agent.core.disk import run_disk
from coding_agent.core.safety import Decision, SafetyPolicy, PROTECTED_NAMES, protected


MAX_BYTES = 12_000
MAX_LIMIT = 1_000
PATH = {"type": "string", "description": "工作区内的路径，默认当前工作区"}
LIMIT = {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}


def _target(path: str, workspace_root: str, limit: int, full_access: bool) -> Path:
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit 必须是 1 至 {MAX_LIMIT} 的整数。")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path 必须是非空字符串。")
    target = (Path(workspace_root).resolve() / path).resolve()
    if SafetyPolicy(workspace_root, full_access).check_path(path, expected=target) is not Decision.ALLOW:
        raise ValueError(f"路径不在可访问的工作区内：{path}")
    target.stat()
    return target


def _check_pattern(pattern: str) -> None:
    if not isinstance(pattern, str) or not pattern or "\x00" in pattern or "\n" in pattern or "\r" in pattern:
        raise ValueError("pattern 必须是非空的单行字符串。")
    if len(pattern) > 1024:
        raise ValueError("pattern 最多 1024 个字符。")


def _format(text: str) -> str:
    return text.replace("\r", "\\r").replace("\n", "\\n").replace("\x1b", "\\x1b")


class _Results:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.rows: list[str] = []
        self.size = 0
        self.truncated = False

    def add(self, row: str) -> bool:
        size = len(row.encode("utf-8")) + 1
        if len(self.rows) >= self.limit or self.size + size > MAX_BYTES:
            self.truncated = True
            return False
        self.rows.append(row)
        self.size += size
        return True

    def result(self, empty: str) -> ToolResult:
        content = "\n".join(self.rows) or empty
        if self.truncated:
            content += "\n（结果达到条数或字节上限，请缩小范围或调整 limit。）"
        return ToolResult(True, content, meta={"count": len(self.rows), "truncated": self.truncated})


def _rg_path() -> Path:
    name = "rg.exe" if os.name == "nt" else "rg"
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        candidate = directory / name
        if directory.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise FileNotFoundError("找不到 ripgrep（rg）。请将 rg 加入 PATH。")


def _visible_match(path: Path) -> bool:
    """rg 的忽略规则不识别文件身份，返回匹配行前复查。"""
    try:
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and not protected(path) and path.resolve(strict=True) == path)
    except (OSError, ValueError, RuntimeError):
        return False


async def _search(
    args: list[str], cwd: Path, results: _Results, *,
    path_matches: Callable[[str], bool] | None = None,
) -> None:
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    exclusions = [*PROTECTED_NAMES, ".coding-agent/stop-*"]
    if cwd.name.casefold() == ".coding-agent":
        exclusions += [p.split("/")[1] for p in exclusions if p.startswith(".coding-agent/")]
    # rg 使用绝对路径启动，仅保留平台运行与用户忽略规则需要的目录。
    protected = await run_disk(credential_env_names)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "HOME", "USERPROFILE", "XDG_CONFIG_HOME")
           if k in os.environ and k not in protected}
    with TemporaryFile() as errors:
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            str(_rg_path()), "--no-config", "--color=never", "--hidden", "--no-require-git",
            *(arg for pattern in exclusions for arg in ("--iglob", "!**/" + pattern)), "--sort", "path", "--path-separator", "/", "--null",
            *args, cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE, stderr=errors,
            stdin=asyncio.subprocess.DEVNULL, **options,
        ))
        process = None
        try:
            async with asyncio.timeout(30):
                process = await asyncio.shield(launch)
                reader = process.stdout
                assert reader is not None
                while True:
                    try:
                        raw_path = await reader.readuntil(b"\x00")
                    except asyncio.IncompleteReadError as exc:
                        if exc.partial:
                            raise ValueError("rg 返回了不完整的路径记录。") from exc
                        break
                    path = raw_path[:-1].decode("utf-8", errors="replace").removeprefix("./")
                    if path_matches is None:
                        line = (await reader.readline()).decode("utf-8", errors="replace").rstrip("\r\n")
                        if not await run_disk(_visible_match, cwd / os.fsdecode(raw_path[:-1])):
                            continue
                        row = f"{_format(path)}:{_format(line)}"
                    else:
                        if not path_matches(path):
                            continue
                        row = _format(path)
                    if not results.add(row):
                        return
                code = await process.wait()
                if code not in (0, 1):
                    errors.seek(0)
                    detail = errors.read(2000).decode("utf-8", errors="replace").strip()
                    raise ValueError(f"rg 执行失败（退出码 {code}）：{detail}")
        finally:
            if process is None:
                process = await launch
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            # 读到 EOF 才能让 asyncio 释放管道并完成进程回收。
            if process.stdout is not None:
                while await process.stdout.read(8192):
                    pass
            await process.wait()


def _glob_matches(path: str, pattern: str) -> bool:
    if "/" not in pattern:
        return fnmatchcase(path.rsplit("/", 1)[-1], pattern)
    parts = path.split("/")
    positions = {0}
    for token in pattern.removeprefix("./").split("/"):
        if not positions:
            return False
        if token == "**":
            positions = set(range(min(positions), len(parts) + 1))
        else:
            positions = {i + 1 for i in positions if i < len(parts) and fnmatchcase(parts[i], token)}
    return len(parts) in positions


async def grep(
    pattern: str, path: str = ".", limit: int = 100, literal: bool = False,
    ignore_case: bool = False, *, workspace_root: str, full_access: bool = False,
) -> ToolResult:
    try:
        _check_pattern(pattern)
        if type(literal) is not bool or type(ignore_case) is not bool:
            raise ValueError("literal 和 ignore_case 必须是布尔值。")
        target = _target(path, workspace_root, limit, full_access)
        if not target.is_dir() and not target.is_file():
            raise ValueError("grep 只接受普通文件或目录。")
        if not target.is_dir() and not await run_disk(_visible_match, target):
            raise ValueError("grep 只读取路径稳定、无硬链接的普通文件。")
        cwd, entry = (target, ".") if target.is_dir() else (target.parent, "./" + target.name)
        args = ["--with-filename", "--line-number", "--no-heading", "--max-columns", "400", "--max-columns-preview"]
        if literal:
            args.append("--fixed-strings")
        if ignore_case:
            args.append("--ignore-case")
        results = _Results(limit)
        await _search([*args, "--", pattern, entry], cwd, results)
        return results.result("未找到匹配行。")
    except TimeoutError:
        return ToolResult(False, "grep 超时（30 秒），请缩小搜索范围。")
    except (OSError, ValueError, RuntimeError) as exc:
        return ToolResult(False, f"grep 失败：{exc}")


async def find(pattern: str, path: str = ".", limit: int = 1000, *, workspace_root: str, full_access: bool = False) -> ToolResult:
    try:
        _check_pattern(pattern)
        target = _target(path, workspace_root, limit, full_access)
        if not target.is_dir():
            raise ValueError("find 只接受目录。")
        results = _Results(limit)
        await _search(
            ["--files", "--", "."], target, results,
            path_matches=lambda candidate: _glob_matches(candidate, pattern),
        )
        return results.result("未找到匹配文件。")
    except TimeoutError:
        return ToolResult(False, "find 超时（30 秒），请缩小搜索范围。")
    except (OSError, ValueError, RuntimeError) as exc:
        return ToolResult(False, f"find 失败：{exc}")


def _list_directory(target: Path, limit: int) -> ToolResult:
    results = _Results(limit)
    with os.scandir(target) as entries:
        rows = nsmallest(limit + 1, ((e.name, e.is_dir(follow_symlinks=False)) for e in entries if e.name == ".git" or not protected(target / e.name)))
    for name, directory in rows:
        if not results.add(_format(name) + ("/" if directory else "")):
            break
    return results.result("目录为空。")


async def ls(path: str = ".", limit: int = 500, *, workspace_root: str, full_access: bool = False) -> ToolResult:
    try:
        target = _target(path, workspace_root, limit, full_access)
        return await run_disk(_list_directory, target, limit)
    except (OSError, ValueError, RuntimeError) as exc:
        return ToolResult(False, f"ls 失败：{exc}")


GREP = Tool("grep", "搜索文本内容，返回文件路径、行号和匹配行。递归搜索遵循忽略规则。", {
    "type": "object",
    "properties": {
        "pattern": {"type": "string", "description": "正则表达式或字面文本"},
        "path": PATH, "limit": {**LIMIT, "default": 100},
        "literal": {"type": "boolean", "default": False},
        "ignore_case": {"type": "boolean", "default": False},
    },
    "required": ["pattern"],
}, grep)

FIND = Tool("find", "按 glob 查找文件，返回相对搜索目录的路径。遵循忽略规则。", {
    "type": "object",
    "properties": {
        "pattern": {"type": "string", "description": "例如 *.py 或 src/**/*.py"},
        "path": PATH, "limit": {**LIMIT, "default": 1000},
    },
    "required": ["pattern"],
}, find)

LS = Tool("ls", "列出一层目录，包含点文件，目录名称以 / 结尾。", {
    "type": "object", "properties": {"path": PATH, "limit": {**LIMIT, "default": 500}},
}, ls, parallel_safe=True)
