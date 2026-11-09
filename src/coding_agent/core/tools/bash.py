"""bash 工具：执行 shell 命令并回收 stdout、stderr 和退出码。

执行前检查命令规则；DENY 和 ASK 均不启动进程。
输出保留有限的头尾内容，超时或取消时清理进程树。
Windows 进程清理已有测试，POSIX 分支尚未实测。

工作区仅作为初始 cwd，命令仍可切换目录或访问工作区外路径。
命令规则检查不构成文件系统沙箱。
"""




from __future__ import annotations

import asyncio
import codecs
import logging
import os
import shutil
import signal
import subprocess
from pathlib import Path
from tempfile import TemporaryFile

from coding_agent.core.disk import run_disk
from coding_agent.core.safety import Decision, SafetyPolicy

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "command": {"type": "string", "description": "要执行的 Bash 命令"},
        "timeout_sec": {
            "type": "integer",
            "description": "超时秒数，默认 60",
            "default": 60,
        },
    },
    "required": ["command"],
}


def resolve_bash(shell_path: str | None) -> Path:
    if shell_path is not None:
        candidate = Path(shell_path).expanduser()
        if not candidate.is_absolute() or not candidate.is_file():
            raise ValueError(f"AGENT_BASH_PATH 必须指向存在的 Bash 可执行文件（绝对路径）：{shell_path}")
        return candidate

    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            if directory := os.environ.get(variable):
                candidate = Path(directory) / "Git" / "bin" / "bash.exe"
                if candidate.is_absolute() and candidate.is_file():
                    return candidate

        path_dirs = [Path(entry) for entry in os.get_exec_path() if Path(entry).is_absolute()]
        for directory in path_dirs:
            if directory.name.lower() == "cmd" and (directory / "git.exe").is_file():
                candidate = directory.parent / "bin" / "bash.exe"
                if candidate.is_file():
                    return candidate
        for directory in path_dirs:
            # 系统的旧 WSL 入口和商店别名需要单独处理命令传递与工作目录。
            if directory.name.lower() in {"system32", "sysnative", "windowsapps"}:
                continue
            candidate = directory / "bash.exe"
            if candidate.is_file():
                return candidate
    elif bash := shutil.which("bash"):
        return Path(bash).absolute()

    raise FileNotFoundError("找不到 Bash。请将 Bash 加入 PATH，或设置 AGENT_BASH_PATH。Windows 可安装 Git for Windows。")


def _read_output(file, fallback_encoding: str, limit: int = 12000) -> str:
    file.seek(0, os.SEEK_END)
    size = file.tell()
    file.seek(0)

    if size <= limit:
        data = file.read(limit)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode(fallback_encoding, errors="replace")

    half = limit // 2
    head = file.read(half)
    file.seek(-half, os.SEEK_END)
    tail = file.read(half)

    try:
        # 截断可能切开 UTF-8 字符，只忽略切口处的不完整字节。
        utf8_head = codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
        tail_start = tail[:3].lstrip(bytes(range(0x80, 0xC0)))
        utf8_tail = (tail_start + tail[3:]).decode("utf-8")
        decoded_head, decoded_tail = utf8_head, utf8_tail
    except UnicodeDecodeError:
        decoded_head = head.decode(fallback_encoding, errors="replace")
        decoded_tail = tail.decode(fallback_encoding, errors="replace")

    return f"{decoded_head}\n...省略 {size - len(head) - len(tail)} 字节...\n{decoded_tail}"


async def _kill_tree(
    process: asyncio.subprocess.Process,
) -> None:
    try:
        if os.name == "nt":
            if process.returncode is not None:
                return

            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            try:
                code = await asyncio.wait_for(
                    killer.wait(), timeout=5
                )
            finally:
                if killer.returncode is None:
                    killer.kill()
                    await killer.wait()

            if code != 0 and process.returncode is None:
                raise RuntimeError(
                    "终止进程树失败，请检查是否有残留子进程。"
                )
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass

        await asyncio.wait_for(process.wait(), timeout=5)


async def execute(
    command: str,
    timeout_sec: int = 60,
    *,
    workspace_root: str,
    shell_path: str | None = None,
    fallback_encoding: str | None = None,
    approved_command: tuple[str, str] | None = None,
) -> ToolResult:
    if not isinstance(command, str) or not command.strip():
        return ToolResult(False, "command 必须是非空字符串。")

    if "\x00" in command:
        return ToolResult(False, "command 不能包含空字节。")

    if type(timeout_sec) is not int or timeout_sec < 1:
        return ToolResult(False, "timeout_sec 必须是正整数。")

    decision = SafetyPolicy(workspace_root).check_command(
        command
    )

    if decision is Decision.DENY:
        return ToolResult(
            False,
            "命令被安全策略拒绝。",
            meta={"decision": "deny"},
        )

    approved = approved_command is not None and approved_command == (command, str(Path(workspace_root).resolve()))
    if decision is Decision.ASK and not approved:
        return ToolResult(
            False,
            "该命令需要人工审批，尚未执行。",
            meta={
                "decision": "ask",
                "requires_approval": True,
            },
        )

    try:
        workspace = Path(workspace_root).resolve(strict=True)
        if not workspace.is_dir():
            return ToolResult(False, "工作区必须是目录。")

        shell = resolve_bash(shell_path)
        fallback = fallback_encoding or ("oem" if os.name == "nt" else "utf-8")
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if os.name == "nt"
            else {"start_new_session": True}
        )

        environment = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }

        # 日志暂存磁盘；
        # 需要实时展示或磁盘限额时改用有界 PIPE。
        with TemporaryFile() as out_file, TemporaryFile() as err_file:
            launch = asyncio.create_task(asyncio.create_subprocess_exec(
                str(shell), "-c", command,
                cwd=workspace,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                env=environment,
                **options,
            ))

            timed_out = False

            try:
                process = await asyncio.shield(launch)
                try:
                    await asyncio.wait_for(process.wait(), timeout=timeout_sec)
                except TimeoutError:
                    timed_out = True
                    await _kill_tree(process)
            except asyncio.CancelledError:
                # 即使取消发生在启动期间，也先取得进程句柄再清理。
                try:
                    await _kill_tree(await launch)
                except (OSError, RuntimeError, TimeoutError) as exc:
                    logging.getLogger(__name__).error(
                        "命令取消时无法确认进程树清理完成（%s），请核对残留进程。", type(exc).__name__
                    )
                raise

            stdout = await run_disk(_read_output, out_file, fallback)
            stderr = await run_disk(_read_output, err_file, fallback)

        status = f"exit_code={process.returncode}"
        if timed_out:
            status += f"，命令执行超时（{timeout_sec} 秒）"

        return ToolResult(
            ok=not timed_out and process.returncode == 0,
            content=(
                f"{status}\n"
                f"stdout:\n{stdout or '(空)'}\n"
                f"stderr:\n{stderr or '(空)'}"
            ),
            meta={
                "exit_code": process.returncode,
                "timed_out": timed_out,
                "stdout": stdout,
                "stderr": stderr,
            },
        )
    except (
        OSError,
        LookupError,
        ValueError,
        RuntimeError,
        TimeoutError,
    ) as exc:
        return ToolResult(False, f"命令执行失败：{exc}")


BASH = Tool(
    name="bash",
    description="使用 Bash 语法执行命令，初始目录为工作区，返回退出码、stdout 和 stderr。",
    parameters=SCHEMA,
    execute=execute,
)
