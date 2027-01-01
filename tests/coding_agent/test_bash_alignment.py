"""11-13 tasks 01–04: local boundaries and real processes, no model simulation."""
import asyncio
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

import pytest

from coding_agent.host.shell import execution as bash, local_bash
from coding_agent.host.shell.bash_input import MAX_TIMEOUT, execution_arguments
from coding_agent.host.shell.local_bash import execute_local, shell_command
from coding_agent.host.output_accumulator import OutputAccumulator, truncate_tail
from coding_agent.host import output_accumulator as module
from coding_agent.host.session.approval import approval_request
from coding_agent.host.session.store import SessionStore
from tests.coding_agent.test_approval import paused


@pytest.mark.parametrize("value", [0, -1, True, False, None, "1", float("nan"), float("inf"), -float("inf"), MAX_TIMEOUT + .001, 10**1000])
async def test_invalid_input_never_reaches_backend(tmp_path, monkeypatch, value):
    async def forbidden(*args, **kwargs):
        pytest.fail("invalid input started backend")
    monkeypatch.setattr(bash, "execute_local", forbidden)
    result = await bash.execute("printf safe", timeout=value, workspace_root=str(tmp_path))
    assert not result.ok and "timeout" in result.content


@pytest.mark.parametrize("arguments", [{}, {"command": ""}, {"command": "\0"},
    {"command": "echo x", "timeout_sec": 3}, {"command": "echo x", "extra": 1}])
async def test_unknown_and_bad_commands_never_start(tmp_path, monkeypatch, arguments):
    async def forbidden(*args, **kwargs):
        pytest.fail("invalid command started backend")
    monkeypatch.setattr(bash, "execute_local", forbidden)
    assert not (await bash.execute(**arguments, workspace_root=str(tmp_path))).ok


@pytest.mark.parametrize("arguments,expected", [({}, 120), ({"timeout": .01}, .01),
    ({"timeout": MAX_TIMEOUT}, MAX_TIMEOUT), ({"timeout": MAX_TIMEOUT - .001}, MAX_TIMEOUT - .001)])
async def test_timeout_default_and_explicit_override(tmp_path, monkeypatch, arguments, expected):
    calls = []
    async def backend(command, cwd, **options):
        calls.append(options["timeout"])
        await options["on_data"](b"ok")
        return {"exit_code": 0, "timed_out": False}
    monkeypatch.setattr(bash, "execute_local", backend)
    result = await bash.execute("echo ok", workspace_root=str(tmp_path), **arguments)
    assert result.ok and calls == [expected]
    assert result.meta["full_output_path"] is None


@pytest.mark.parametrize("contract,expected", [(2, None), (3, None), (5, 120)])
async def test_approved_timeout_by_contract(tmp_path, monkeypatch, contract, expected):
    calls = []

    async def backend(command, cwd, **options):
        calls.append(options["timeout"])
        return {"exit_code": 0, "timed_out": False}

    monkeypatch.setattr(bash, "execute_local", backend)
    command = "echo safe # rm"
    args = execution_arguments({"command": command}, contract=contract)
    result = await bash.execute(**args, workspace_root=str(tmp_path),
                                approved_command=(command, str(tmp_path.resolve())))
    assert result.ok and calls == [expected]


@pytest.mark.parametrize("extra,contract,expected", [({}, None, 60), ({"timeout_sec": 3}, None, 3),
    ({"timeout": .5}, None, .5), ({}, 2, None)])
def test_history_keeps_arguments_and_exact_token(tmp_path, extra, contract, expected):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    state = store.load(sid)
    call = state.messages[-3]["tool_calls"][0]
    original = {"command": "echo safe # rm", **extra}
    call["function"]["arguments"] = json.dumps(original)
    if contract:
        state.messages[-2]["approval_contract"] = contract
    shell = str(local_bash.resolve_bash(None))
    payload = {"state": asdict(state), "workspace": str(tmp_path.resolve()), "shell": shell}
    # 旧版审批快照没有前缀校准字段。
    assert payload["state"].pop("prompt_sample") is None
    token = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    request = approval_request(state, str(tmp_path), shell)
    assert request["token"] == token and request["arguments"] == original
    assert request["execution_arguments"].get("timeout") == expected
    call["function"]["arguments"] = json.dumps({**original, "command": "echo changed # rm"})
    assert approval_request(state, str(tmp_path), shell)["token"] != token


@pytest.mark.parametrize("extra", [{"timeout_sec": True}, {"timeout_sec": .5}, {"timeout_sec": 0},
    {"timeout_sec": 3, "timeout": 3}, {"timeout": float("nan")}, {"unknown": 3}])
def test_invalid_history_refused(extra):
    with pytest.raises(ValueError):
        execution_arguments({"command": "echo safe", **extra})


@pytest.mark.parametrize("count", [1999, 2000, 2001])
def test_line_limit_and_trailing_newline(count):
    text = "\n".join(str(n) for n in range(count)) + "\n"
    a = OutputAccumulator()
    try:
        a.append(text.encode())
        a.finish()
        snap = a.snapshot()
        trunc = snap["truncation"]
        assert trunc["total_lines"] == count
        assert trunc["truncated"] == (count > 2000)
        assert trunc["output_lines"] == min(count, 2000)
        assert snap["content"] == (text if count <= 2000 else "\n".join(str(n) for n in range(1, 2001)))
    finally:
        a.close()


@pytest.mark.parametrize("size", [51199, 51200, 51201])
def test_byte_boundary(size):
    a = OutputAccumulator()
    try:
        a.append(b"x" * size)
        a.finish()
        snap = a.snapshot()
        assert snap["content"] == "x" * min(size, 51200)
        assert snap["truncation"]["last_line_partial"] == (size > 51200)
        assert snap["truncation"]["total_bytes"] == size
        if size > 51200:
            assert Path(snap["full_output_path"]).read_bytes() == b"x" * size
        else:
            assert snap["full_output_path"] is None
    finally:
        a.close()


def test_incremental_unicode_invalid_and_finish():
    a = OutputAccumulator()
    raw = "中文😀\n".encode() + b"\xff\xe4\xb8"
    for byte in raw:
        a.append(bytes([byte]))
    a.finish()
    a.finish()
    snap = a.snapshot()
    assert snap["content"] == "中文😀\n��"
    assert (a.raw_bytes, a.decoded_bytes, a.total_lines, a.last_line_bytes) == (14, 17, 2, 6)
    a.close()
    assert a.snapshot() == snap
    with pytest.raises(ValueError):
        a.append(b"late")


@pytest.mark.parametrize("raw", [b"\xef", b"\xef\xbb"])
def test_incomplete_bom_is_replaced_at_finish(raw):
    a = OutputAccumulator()
    for value in raw:
        a.append(bytes([value]))
    a.finish()
    a.close()
    assert a.snapshot()["content"] == "�"
    assert a.decoded_bytes == 3


def test_empty_complete_lines_and_partial_last_line():
    assert truncate_tail("")["total_lines"] == 0
    assert truncate_tail("\n")["total_lines"] == 1
    assert truncate_tail("long line\nx\ny\n", max_bytes=4)["content"] == "x\ny"
    assert truncate_tail("中文😀", max_bytes=5)["content"] == "😀"
    a = OutputAccumulator()
    a.close()
    with pytest.raises(ValueError):
        a.append(b"late")


def test_rolling_tail_counts_raw_log_and_same_path():
    a = OutputAccumulator(max_lines=5, max_bytes=32)
    raw = b"HEAD\n" + b"0123456789\n" * 200 + b"TAIL"
    paths = []
    try:
        for start in range(0, len(raw), 7):
            a.append(raw[start:start + 7])
            assert len(a.tail.encode()) <= 128
            assert sum(map(len, a.raw_chunks)) <= 32
            snap = a.snapshot()
            if snap["full_output_path"]:
                paths.append(snap["full_output_path"])
        a.finish()
        snap = a.snapshot()
        assert snap["content"] == "0123456789\n0123456789\nTAIL"
        assert a.total_lines == 202 and a.last_line_bytes == 4
        assert a.raw_bytes == a.decoded_bytes == len(raw)
        assert len(set(paths)) == 1
        assert Path(paths[0]).read_bytes() == raw
    finally:
        a.close()
    assert a.file is None and a.snapshot() == snap


def test_raw_and_decoded_thresholds_and_finish_flush():
    a = OutputAccumulator(max_bytes=4)
    try:
        a.append(b"\xff\xff")
        snap = a.snapshot()
        assert a.raw_bytes == 2 and a.decoded_bytes == 6
        assert Path(snap["full_output_path"]).read_bytes() == b"\xff\xff"
    finally:
        a.close()
    a = OutputAccumulator(max_bytes=2)
    a.append(b"\xe4\xb8")
    assert a.full_output_path is None
    a.finish()
    a.close()
    assert a.snapshot()["content"] == ""  # replacement character cannot fit 2 bytes
    assert Path(a.full_output_path).read_bytes() == b"\xe4\xb8"


def test_bom_raw_threshold_and_rolling_unicode_line_boundary():
    a = OutputAccumulator(max_bytes=4)
    a.append(b"\xef\xbb\xbfhi")
    a.finish()
    a.close()
    snap = a.snapshot()
    assert snap["content"] == "hi" and not snap["truncation"]["truncated"]
    assert (a.raw_bytes, a.decoded_bytes) == (5, 2)
    assert Path(a.full_output_path).read_bytes() == b"\xef\xbb\xbfhi"
    a = OutputAccumulator(max_bytes=16)
    a.append(("中" * 100 + "\nlast\n").encode())
    a.finish()
    a.close()
    assert a.snapshot()["content"] == "last\n"
    assert a.total_lines == 2 and a.last_line_bytes == 0


@pytest.mark.parametrize("mode", ["same", "changed", "success", "empty"])
async def test_varied_commands_require_stable_failure_evidence(tmp_path, mode):
    from agent_ai.types import StreamEvent
    from agent_core.loop import run
    from coding_agent.host.tool_registry import build_default_registry
    tools = build_default_registry(str(tmp_path))

    async def stream(messages, schemas):
        n = len(messages)
        command = "false" if mode == "empty" else "echo missing; false"
        if n == 5 and mode == "changed":
            command = "echo different; false"
        if n == 5 and mode == "success":
            command = "echo ok"
        yield StreamEvent("tool_call", tool_call_id=str(n), tool_name="bash",
                          tool_args_raw=json.dumps({"command": f"{command} # {n}"}))
        yield StreamEvent("done", finish_reason="tool_calls")

    first = await run("task", stream=stream, tools=tools, max_steps=3)
    assert first.stop_reason == "max_steps"
    state = await run("task", stream=stream, tools=tools, initial_state=first, max_steps=6)
    if mode == "same":
        assert state.step == 5 and state.stop_reason == "no_progress"
        with pytest.raises(ValueError, match="no_progress"):
            await run("task", stream=stream, tools=tools, initial_state=state)
    else:
        assert state.stop_reason == "max_steps"


async def test_new_ask_contract_survives_store_export_and_request_view(tmp_path):
    from agent_ai.types import StreamEvent
    from agent_core.loop import run
    from coding_agent.host.tool_registry import build_default_registry
    from coding_agent.plugins.context.budget.policy import CompactPolicy
    from coding_agent.plugins.context.summary.strategy import SummaryContext
    async def stream(messages, schemas):
        yield StreamEvent(kind="tool_call", tool_call_id="ask", tool_name="bash",
                          tool_args_raw='{"command":"echo safe # rm"}')
        yield StreamEvent(kind="done", finish_reason="tool_calls")
    state = await run("task", stream=stream, tools=build_default_registry(str(tmp_path)))
    assert state.stop_reason == "requires_approval"
    assert state.messages[-1]["approval_contract"] == 5
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state.session_id = sid
    store.append_step(sid, state)
    request = store.approval(sid, str(local_bash.resolve_bash(None)), check_policy=False)
    assert request["execution_arguments"] == {"command": "echo safe # rm", "timeout": 120}
    with pytest.raises(ValueError, match="绑定"):
        store.approval(sid, request["shell"])
    imported = store.import_session(store.export(sid, tmp_path / "export.jsonl"))
    restored = store.load(imported)
    assert restored.messages[-1]["approval_contract"] == 5
    view = await SummaryContext(CompactPolicy(32000), None, enabled=False)(restored.messages, [])
    assert all("approval_contract" not in m for m in view)


async def test_real_fractional_timeout_and_tool_log_failure(tmp_path, monkeypatch):
    result = await bash.execute("printf partial; sleep 5", timeout=.2, workspace_root=str(tmp_path))
    assert not result.ok and result.meta["timed_out"]
    assert "partial" in result.meta["output"] and "0.2 秒" in result.content
    def fail(**kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(module, "NamedTemporaryFile", fail)
    result = await asyncio.wait_for(bash.execute("printf '%060000d' 0", workspace_root=str(tmp_path)), 8)
    assert not result.ok and "持久化失败" in result.content
    assert "full_output_path" not in result.meta


@pytest.mark.parametrize("operation", ["create", "write", "flush", "close"])
def test_log_failures_are_visible_and_handles_close(monkeypatch, operation):
    files = []
    original = module.NamedTemporaryFile
    class FaultFile:
        def __init__(self):
            self.inner = original(prefix="li-agent-test-", delete=False)
            self.name = self.inner.name
            files.append(self)
        def write(self, data):
            if operation == "write":
                raise OSError("injected write")
            return self.inner.write(data)
        def flush(self):
            if operation == "flush":
                raise OSError("injected flush")
            self.inner.flush()
        def close(self):
            self.inner.close()
            if operation == "close":
                raise OSError("injected close")
    def factory(**kwargs):
        if operation == "create":
            raise OSError("injected create")
        return FaultFile()
    monkeypatch.setattr(module, "NamedTemporaryFile", factory)
    a = OutputAccumulator(max_bytes=4)
    with pytest.raises(OSError):
        try:
            a.append(b"012345")
            a.snapshot()
        finally:
            a.close()
    assert a.full_output_path is None and a.file is None
    assert all(f.inner.closed for f in files)
    with pytest.raises(OSError):
        a.snapshot()


def test_shell_transports_and_posix_fallback_construction(monkeypatch):
    assert shell_command("C:/Windows/System32/bash.exe", "echo 中文") == (["C:/Windows/System32/bash.exe", "-s"], "echo 中文".encode())
    assert shell_command("C:/Windows/Sysnative/bash.exe", "printf x")[0][-1] == "-s"
    assert shell_command("C:/Program Files/Git/bin/bash.exe", "echo 中文") == (["C:/Program Files/Git/bin/bash.exe", "-c", "echo 中文"], None)
    monkeypatch.setattr(local_bash.os, "name", "posix")
    # Resolve Path before patching os.name: pathlib platform class is host-dependent.
    class MissingPath:
        def __init__(self, value): self.value = value
        def is_file(self): return False
        def absolute(self): return self.value
    monkeypatch.setattr(local_bash, "Path", MissingPath)
    monkeypatch.setattr(local_bash.shutil, "which", lambda name: "/usr/bin/sh" if name == "sh" else None)
    assert local_bash.resolve_bash(None) == "/usr/bin/sh"


@pytest.mark.skipif(os.name != "nt", reason="Windows Git cmd PATH discovery")
def test_windows_git_cmd_path_keeps_native_shell(tmp_path, monkeypatch):
    git_bin, git_cmd = tmp_path / "Git/bin", tmp_path / "Git/cmd"
    system = tmp_path / "Windows/System32"
    for directory in (git_bin, git_cmd, system):
        directory.mkdir(parents=True)
    (git_bin / "bash.exe").touch()
    (git_cmd / "git.exe").touch()
    (system / "bash.exe").touch()
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setattr(local_bash.os, "get_exec_path", lambda: [str(system), str(git_cmd)])
    assert local_bash.resolve_bash(None) == git_bin / "bash.exe"


async def test_real_pipes_delays_order_env_cwd_empty_nonzero(tmp_path):
    root = tmp_path / "中文 space"
    root.mkdir()
    seen = []
    async def on_data(data):
        seen.append(data)
    task = asyncio.create_task(execute_local(
        "printf FIRST; sleep .25; printf SECOND >&2; sleep .25; printf \"$CHECK\"; printf '%s' \"$PWD\"; exit 7",
        str(root), env={**os.environ, "CHECK": "MARK"}, on_data=on_data))
    async with asyncio.timeout(5):
        while not seen:
            await asyncio.sleep(.01)
        assert not task.done()
        status = await task
    output = b"".join(seen).decode()
    assert output.startswith("FIRSTSECOND") and "MARK" in output and "中文 space" in output
    assert status == {"exit_code": 7, "timed_out": False}
    seen.clear()
    assert (await execute_local("true", str(root), on_data=on_data))["exit_code"] == 0
    assert seen == []
    with pytest.raises(FileNotFoundError):
        await execute_local("true", str(root / "missing"), on_data=on_data)
    fake = root / "fake-shell"
    fake.touch()
    with pytest.raises(OSError):
        await execute_local("true", str(root), on_data=on_data, shell_path=str(fake))


async def test_slow_byte_consumer_does_not_drop_other_pipe_after_exit(tmp_path):
    chunks = []
    async def slow(data):
        await asyncio.sleep(.2)
        chunks.append(data)
    result = await asyncio.wait_for(execute_local(
        "printf '%01000d' 0; printf '%01000d' 1 >&2", str(tmp_path), on_data=slow), 5)
    assert result["exit_code"] == 0
    assert sum(map(len, chunks)) == 2000
    assert b"".join(chunks).count(b"1") == 1
