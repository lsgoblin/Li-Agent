import asyncio
import os
import shlex
import subprocess
import sys

import pytest

from coding_agent.core.tools import build_default_registry
from coding_agent.core.tools import bash as bash_module


def python_command(tmp_path, source, name="run.py"):
    script = tmp_path / name
    script.write_text(source, encoding="utf-8")

    args = [sys.executable, str(script)]
    if os.name == "nt":
        return subprocess.list2cmdline(args)

    return shlex.join(args)


@pytest.mark.parametrize("exit_code", [0, 7])
async def test_bash_reports_cwd_output_and_exit(
    tmp_path, exit_code
):
    command = python_command(
        tmp_path,
        "from pathlib import Path\n"
        "import sys\n"
        "print(Path.cwd().resolve())\n"
        "print('中文输出')\n"
        "print('error-message', file=sys.stderr)\n"
        f"raise SystemExit({exit_code})\n",
    )

    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute(command)

    assert result.ok is (exit_code == 0)
    assert result.meta["exit_code"] == exit_code
    assert str(tmp_path.resolve()) in result.meta["stdout"]
    assert "中文输出" in result.meta["stdout"]
    assert "error-message" in result.meta["stderr"]


async def test_bash_truncates_both_streams(tmp_path):
    command = python_command(
        tmp_path,
        "import sys\n"
        "print('HEAD' + 'x' * 50000 + 'TAIL')\n"
        "print('ERR' + 'y' * 50000 + 'END', file=sys.stderr)\n",
    )

    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute(command)

    assert result.ok
    assert "省略" in result.meta["stdout"]
    assert result.meta["stdout"].startswith("HEAD")
    assert result.meta["stdout"].rstrip().endswith("TAIL")
    assert len(result.meta["stdout"]) < 12500
    assert result.meta["stderr"].startswith("ERR")
    assert result.meta["stderr"].rstrip().endswith("END")
    assert len(result.meta["stderr"]) < 12500


@pytest.mark.parametrize(
    "command,decision",
    [
        ("rm -rf /", "deny"),
        ("uv add rich", "ask"),
        ("del notes.txt", "ask"),
        ("erase notes.txt", "ask"),
        ("rmdir /s /q cache", "ask"),
        ("rd /s /q cache", "ask"),
        ("Remove-Item notes.txt", "ask"),
    ],
)
async def test_bash_checks_policy_before_start(
    tmp_path, monkeypatch, command, decision
):
    async def must_not_start(*args, **kwargs):
        pytest.fail("被拦截的命令不应启动进程")

    monkeypatch.setattr(
        bash_module.asyncio,
        "create_subprocess_shell",
        must_not_start,
    )

    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute(command)

    assert not result.ok
    assert result.meta["decision"] == decision
    if decision == "ask":
        assert result.meta["requires_approval"] is True


@pytest.mark.parametrize("timeout", [0, True])
async def test_bash_rejects_invalid_timeout(
    tmp_path, timeout
):
    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute(
        "echo hello",
        timeout_sec=timeout,
    )

    assert not result.ok
    assert "正整数" in result.content


def child_command(tmp_path):
    python_command(
        tmp_path,
        "import time\n"
        "from pathlib import Path\n"
        "time.sleep(3)\n"
        "Path('leaked.txt').write_text('child survived')\n",
        name="child.py",
    )

    return python_command(
        tmp_path,
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, 'child.py'])\n"
        "Path('child.pid').write_text(str(child.pid))\n"
        "print('started', flush=True)\n"
        "time.sleep(30)\n",
    )


async def test_bash_timeout_kills_child_tree(tmp_path):
    command = child_command(tmp_path)
    bash = build_default_registry(str(tmp_path)).get("bash")

    result = await bash.execute(command, timeout_sec=2)

    assert not result.ok
    assert result.meta["timed_out"]
    assert (tmp_path / "child.pid").exists()
    assert "started" in result.meta["stdout"]

    await asyncio.sleep(2)
    assert not (tmp_path / "leaked.txt").exists()


@pytest.mark.parametrize("during_launch", [False, True])
async def test_bash_cancellation_kills_child_tree(tmp_path, monkeypatch, during_launch):
    command = child_command(tmp_path)
    bash = build_default_registry(str(tmp_path)).get("bash")
    launch_gate = asyncio.Event()
    if during_launch:
        launch = asyncio.create_subprocess_shell

        async def delayed_launch(*args, **kwargs):
            process = await launch(*args, **kwargs)
            await launch_gate.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_shell", delayed_launch)
    task = asyncio.create_task(bash.execute(command))

    try:
        async with asyncio.timeout(5):
            while not (tmp_path / "child.pid").exists():
                await asyncio.sleep(0.05)
    finally:
        task.cancel()
        await asyncio.sleep(0)
        launch_gate.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    await asyncio.sleep(3.5)
    assert not (tmp_path / "leaked.txt").exists()
