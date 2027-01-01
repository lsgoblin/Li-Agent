"""Local Bash operations: argv/stdin transport, merged byte callbacks, process cleanup."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import subprocess
import atexit
import sys
import logging
import shlex
import base64
from inspect import isawaitable
from pathlib import Path

from coding_agent.host.shell.bash_input import DEFAULT_TIMEOUT, validate_arguments

_groups = set()
_active = set()
_handlers = {}


def _shutdown_groups():
    for pid in tuple(_groups):
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


atexit.register(_shutdown_groups)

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
        # Keep the existing Windows Git/Python workflow when Git is installed
        # outside Program Files and PATH only exposes its cmd directory.
        for directory in path_dirs:
            if directory.name.lower() == "cmd" and (directory / "git.exe").is_file():
                candidate = directory.parent / "bin" / "bash.exe"
                if candidate.is_file():
                    return candidate
        for directory in path_dirs:
            candidate = directory / "bash.exe"
            if candidate.is_file():
                return candidate
    else:
        if Path("/bin/bash").is_file():
            return Path("/bin/bash")
        if bash := shutil.which("bash") or shutil.which("sh"):
            return Path(bash).absolute()

    raise FileNotFoundError("找不到 Bash。请将 Bash 加入 PATH，或设置 AGENT_BASH_PATH。Windows 可安装 Git for Windows。")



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


def shell_command(shell: str, command: str) -> tuple[list[str], bytes | None]:
    """旧 WSL 入口需要从 stdin 读取，普通 Shell 使用 argv。"""
    normalized = shell.replace("/", "\\").lower()
    if re.fullmatch(r"[a-z]:\\windows\\(?:system32|sysnative)\\bash\.exe", normalized):
        return [shell, "-s"], command.encode("utf-8")
    return [shell, "-c", command], None


def linux_backend():
    if sys.platform == "linux":
        for path in (Path("/usr/bin/bwrap"), Path.home() / ".local/bin/bwrap"):
            if path.is_file() and os.access(path, os.X_OK):
                return path.resolve(strict=True)
    return None


def isolated_environment(env):
    clean = {key: value for key, value in env.items() if key in {"LANG", "LC_ALL", "TERM", "TZ"}}
    clean.update(PATH="/usr/bin:/bin", HOME="/tmp", TMPDIR="/tmp", TMP="/tmp", TEMP="/tmp")
    return clean


def _isolated_command(root, workspace, argv, env, limits=None):
    backend = linux_backend()
    root = Path(root)
    if (not backend or backend.is_relative_to(root) or root.resolve(strict=True) != root
            or root == Path("/") or not workspace.is_relative_to(root)):
        raise ValueError("Linux 受限命令需要工作区外的 Bubblewrap 和有效工作区。")
    if Path(argv[0]).resolve() != Path("/bin/bash").resolve():
        raise ValueError("Linux 受限命令仅支持系统 Bash。")
    # No host home, agent sockets, inherited startup scripts or proxy environment.
    launch = [str(backend), "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
              "--new-session", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
              "--dev", "/dev", "--proc", "/proc"]
    limits = limits or {}
    if "tmpfs" in limits:
        if limits["tmpfs"] % os.sysconf("SC_PAGE_SIZE"):
            raise ValueError("sandbox_tmp_bytes 必须是系统页大小的整数倍。")
        launch.extend(["--size", str(limits["tmpfs"])])
    launch.extend(["--tmpfs", "/tmp", "--bind", str(root), "/work",
                   "--chdir", str(Path("/work") / workspace.relative_to(root))])
    for name in ("bin", "sbin", "lib", "lib64"):
        if Path("/usr", name).is_dir():
            launch.extend(["--symlink", "usr/" + name, "/" + name])
    launch.extend(["--remount-ro", "/", "--"])
    # 在隔离环境内设置软、硬限制。NPROC 按真实 UID 计数，可能小于剩余进程槽。
    bounds = [f"--{name}={limits[name]}:{limits[name]}" for name in ("nproc", "fsize") if name in limits]
    if bounds:
        launch.extend(["/usr/bin/prlimit", *bounds, "--"])
    launch.extend(["/bin/bash", "--noprofile", "--norc", *argv[1:]])
    return launch, isolated_environment(env or {})


async def execute_local(command, cwd, *, on_data, timeout=DEFAULT_TIMEOUT, env=None, shell_path=None,
                        write_root=None, sandbox_limits=None):
    """Deliver both streams in callback receipt order; callbacks may be async.

    Reader backpressure and StreamReader limits bound queued bytes. This does not
    reconstruct the OS-global write order of two independent pipes.
    """
    validate_arguments({"command": command, **({"timeout": timeout} if timeout is not None else {})})
    workspace = Path(cwd).resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("工作区必须是目录。")
    shell = resolve_bash(shell_path)
    argv, input_bytes = shell_command(str(shell), command)
    if sandbox_limits and (write_root is None or sys.platform != "linux"):
        raise ValueError("当前平台无法保证 Linux 受限命令资源上限。")
    if write_root is not None and sys.platform == "linux":
        argv, env = _isolated_command(write_root, workspace, argv, env, sandbox_limits)
    elif write_root is not None:
        if sys.platform != "darwin":
            raise ValueError("当前平台无法限制 Bash 写入范围，请改用工作区文件工具。")
        profile = ('(version 1)(allow default)(deny file-write*)'
                   '(allow file-write* (subpath (param "ROOT")) (literal "/dev/null"))')
        argv = ["/usr/bin/sandbox-exec", "-D", f"ROOT={write_root}", "-p", profile, *argv]
    if input_bytes is not None:
        # Keep the Linux owner alive until its pipes fall idle; the legacy
        # Windows bridge otherwise closes when the immediate Linux parent exits.
        source = str(Path(__file__).resolve().parents[3])
        runner = "import sys;sys.path.insert(0,sys.argv[1]);from coding_agent.host.shell.wsl_supervisor import run;run(sys.argv[2])"
        encoded = base64.b64encode(command.encode("utf-8")).decode("ascii")
        script = ("command -v python3 >/dev/null || { echo 'Legacy WSL supervision requires python3; use Git Bash or install Python 3 in WSL.' >&2; exit 127; }; "
                  + "python3 -c " + shlex.quote(runner) + ' "$(wslpath -a '
                  + shlex.quote(source) + ')" ' + shlex.quote(encoded) + "\n")
        input_bytes = script.encode("utf-8")
    options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
               else {"start_new_session": True})
    launch = asyncio.create_task(asyncio.create_subprocess_exec(
        *argv, cwd=workspace, env=env,
        stdin=asyncio.subprocess.PIPE if input_bytes is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options,
    ))
    tasks = []
    process = None
    job = None
    owner = asyncio.current_task()
    if os.name != "nt":
        _active.add(owner)
        if len(_active) == 1:
            for sig in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) == signal.SIG_DFL:
                    asyncio.get_running_loop().add_signal_handler(sig, lambda: [t.cancel() for t in tuple(_active)])
                    _handlers[sig] = signal.SIG_DFL
    lock = asyncio.Lock()
    last_data = asyncio.get_running_loop().time()

    async def read(stream):
        nonlocal last_data
        while data := await stream.read(16384):
            async with lock:
                last_data = asyncio.get_running_loop().time()
                value = on_data(data)
                if isawaitable(value):
                    await value
                # Callback backpressure must not consume the pipe idle grace.
                last_data = asyncio.get_running_loop().time()

    async def write():
        try:
            process.stdin.write(input_bytes)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass  # Shell may exit before consuming stdin.
        finally:
            process.stdin.close()
            await process.stdin.wait_closed()

    async def wait_output():
        # asyncio Process.wait can itself wait for inherited pipe EOF. Observe
        # returncode separately; data after exit re-arms the pipe idle grace.
        exited_at = None
        while True:
            for task in tasks:
                if task.done():
                    task.result()
            now = asyncio.get_running_loop().time()
            if process.returncode is not None:
                if exited_at is None:
                    exited_at = now
                if all(task.done() for task in tasks) or (not lock.locked() and now - max(exited_at, last_data) >= .1):
                    return
            await asyncio.sleep(.01)

    timed_out = False
    try:
        process = await asyncio.shield(launch)
        if os.name != "nt":
            _groups.add(process.pid)
        if os.name == "nt":
            from coding_agent.host.shell.windows_job import WindowsJob
            job = WindowsJob()
            try:
                job.attach(process.pid)
            except OSError:
                # A short-lived shell may already be reaped; inherited pipes
                # still require a verified tree owner, so only allow EOF here.
                if process.returncode is None:
                    raise
        tasks = [asyncio.create_task(read(process.stdout)), asyncio.create_task(read(process.stderr))]
        if input_bytes is not None:
            tasks.append(asyncio.create_task(write()))
        try:
            await asyncio.wait_for(wait_output(), timeout)
        except TimeoutError:
            timed_out = True
            if job is not None:
                job.close()
            await _kill_tree(process)
            await asyncio.wait_for(asyncio.gather(*tasks), 5)
        return {"exit_code": process.returncode, "timed_out": timed_out}
    except BaseException as error:
        # Shield launch so cancellation never loses the actual process handle.
        if process is None:
            process = await launch
        try:
            await _kill_tree(process)
        except (OSError, RuntimeError, TimeoutError) as exc:
            import logging
            logging.getLogger(__name__).error("无法确认进程树清理完成：%s", type(exc).__name__)
            error.add_note("无法确认进程树清理完成，请核对残留进程。")
            if not isinstance(error, asyncio.CancelledError):
                raise RuntimeError("执行失败且无法确认进程树清理完成。") from exc
        raise
    finally:
        original_error = sys.exception()
        try:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                if process is not None:
                    process._transport.close()
            finally:
                if job is not None:
                    job.close()
                elif process is not None and os.name != "nt":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        except Exception as cleanup:
            if isinstance(original_error, asyncio.CancelledError):
                original_error.add_note("进程清理失败，请核对残留进程。")
                logging.getLogger(__name__).error("取消时进程清理失败：%s", type(cleanup).__name__)
            else:
                raise RuntimeError("无法确认进程树清理完成，请核对残留进程。") from cleanup
        finally:
            if process is not None:
                _groups.discard(process.pid)
            _active.discard(owner)
            if os.name != "nt" and not _active:
                for sig, previous in tuple(_handlers.items()):
                    asyncio.get_running_loop().remove_signal_handler(sig)
                    signal.signal(sig, previous)
                _handlers.clear()


def create_local_bash_operations(*, shell_path=None):
    async def operations(command, cwd, **options):
        options["shell_path"] = options.get("shell_path") or shell_path
        return await execute_local(command, cwd, **options)
    operations.shell_path = shell_path
    return operations
