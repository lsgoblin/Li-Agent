import asyncio
import os
import shlex
import sys
from pathlib import Path

import pytest

from coding_agent.harness.tool_registry import build_default_registry
from coding_agent.core.shell import execution as bash_module


def python_command(tmp_path, source, name="run.py"):
    script = tmp_path / name
    script.write_text(source, encoding="utf-8")

    return shlex.join([Path(sys.executable).as_posix(), script.as_posix()])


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
        name="a script.py",
    )

    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute(f"[[ -n $BASH_VERSION ]] && {command}")

    assert result.ok is (exit_code == 0)
    assert result.meta["exit_code"] == exit_code
    assert str(tmp_path.resolve()) in result.meta["output"]
    assert "中文输出" in result.meta["output"]
    assert "error-message" in result.meta["output"]


@pytest.mark.skipif(os.name != "nt", reason="Windows CMD 输出代码页")
async def test_bash_decodes_native_chinese_output(tmp_path):
    (tmp_path / "中文.txt").touch()
    bash = build_default_registry(str(tmp_path), bash_fallback_encoding="gbk").get("bash")
    result = await bash.execute('MSYS2_ARG_CONV_EXCL="*" cmd.exe /d /c "chcp 936 >nul & dir /b"')
    assert result.ok, result.content
    assert result.meta["output"].strip() == "中文.txt"


def test_truncated_utf8_keeps_character_boundaries():
    from coding_agent.core.output_accumulator import truncate_tail
    output = truncate_tail("中文" * 8, max_bytes=10)
    assert output["content"] == "文中文"
    assert output["last_line_partial"]


async def test_bash_reports_missing_explicit_path_without_falling_back(tmp_path):
    bash = build_default_registry(str(tmp_path), bash_path=str(tmp_path / "absent-bash")).get("bash")
    result = await bash.execute("echo unexpected")
    assert not result.ok
    assert "AGENT_BASH_PATH" in result.content


async def test_bash_reports_no_installation(tmp_path, monkeypatch):
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    # POSIX 还会优先检查绝对路径，仅清空 PATH 不能模拟未安装。
    is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: path != Path("/bin/bash") and is_file(path))
    bash = build_default_registry(str(tmp_path)).get("bash")
    result = await bash.execute("echo unexpected")
    assert not result.ok
    assert "找不到 Bash" in result.content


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
    assert result.meta["truncation"]["truncated"]
    assert len(result.meta["output"].encode("utf-8")) <= 51200
    raw = Path(result.meta["full_output_path"]).read_bytes()
    assert b"HEAD" in raw and b"TAIL" in raw and b"ERR" in raw and b"END" in raw
    assert len(raw) == 100014 + 2 * len(os.linesep)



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
        "create_subprocess_exec",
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
        timeout=timeout,
    )

    assert not result.ok
    assert "有限正数" in result.content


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


@pytest.mark.parametrize("omitted", [True, False])
async def test_bash_timeout_kills_child_tree(tmp_path, monkeypatch, omitted):
    monkeypatch.setattr("coding_agent.core.shell.execution.DEFAULT_TIMEOUT", 2)
    command = child_command(tmp_path)
    bash = build_default_registry(str(tmp_path)).get("bash")

    result = await bash.execute(command, **({} if omitted else {"timeout": 2}))

    assert not result.ok
    assert result.meta["timed_out"]
    assert (tmp_path / "child.pid").exists()
    assert "started" in result.meta["output"]

    await asyncio.sleep(2)
    assert not (tmp_path / "leaked.txt").exists()


@pytest.mark.parametrize("during_launch", [False, True])
async def test_bash_cancellation_kills_child_tree(tmp_path, monkeypatch, during_launch):
    command = child_command(tmp_path)
    bash = build_default_registry(str(tmp_path)).get("bash")
    launch_gate = asyncio.Event()
    if during_launch:
        launch = asyncio.create_subprocess_exec

        async def delayed_launch(*args, **kwargs):
            process = await launch(*args, **kwargs)
            await launch_gate.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_launch)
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
