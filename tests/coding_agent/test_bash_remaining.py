import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path
import shlex
import sys
import time
import subprocess

import pytest

from agent_core.loop import run
from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.plugins.shell.bash import create_bash_tool
from coding_agent.host.shell.bash_options import BashOptions
from coding_agent.host.session.store import SessionStore
from coding_agent.host.console.render import bash_output


async def test_trailing_update_arrives_while_backend_is_silent(tmp_path):
    gate = asyncio.Event()
    seen = []
    async def backend(command, cwd, **kw):
        await kw["on_data"](b"first")
        await asyncio.sleep(.03)
        await kw["on_data"](b"last")
        await asyncio.wait_for(gate.wait(), 2)
        return {"exit_code": 0, "timed_out": False}
    def observe(result):
        seen.append(result.meta["output"])
        if result.meta["output"] == "firstlast": gate.set()
    tool = create_bash_tool(str(tmp_path), options=BashOptions(operations=backend))
    result = await tool.execute("printf first", on_update=observe)
    assert result.ok and "firstlast" in seen


async def test_factory_prefix_hook_and_forbidden_backend(tmp_path):
    calls = []
    def hook(context):
        context["env"]["CHECK"] = "ok"
        return context
    async def backend(command, cwd, **kw):
        calls.append((command, cwd, kw["env"]["CHECK"]))
        return {"exit_code": 0, "timed_out": False}
    options = BashOptions(operations=backend, command_prefix="echo prefix; ", spawn_hook=hook, spawn_hook_is_pure=True)
    tool = create_bash_tool(str(tmp_path), options=options)
    assert (await tool.execute("echo hi")).ok
    assert calls == [("echo prefix; \necho hi", str(tmp_path.resolve()), "ok")]
    assert (await tool.execute("echo hi # rm")).meta["requires_approval"]
    assert len(calls) == 1
    assert not (await tool.execute("rm -rf /")).ok
    assert not (await create_bash_tool(str(tmp_path), options=replace(options, spawn_hook_is_pure=False)).execute("echo hi")).ok
    assert "operations" not in tool.parameters["properties"]


@pytest.mark.parametrize("raw_ask", [True, False])
async def test_actual_context_token_invalidates_and_import_replays(tmp_path, monkeypatch, raw_ask):
    calls = []
    async def backend(command, cwd, **kw):
        calls.append((command, cwd))
        return {"exit_code": 0, "timed_out": False}
    def hook(context):
        context["env"]["CHECK"] = "one"
        return context
    prefix = "printf prefix; " if raw_ask else "printf prefix; # rm"
    raw_command = "echo hi # rm" if raw_ask else "echo hi"
    final_command = prefix + "\n" + raw_command
    options = BashOptions(operations=backend, spawn_hook=hook, spawn_hook_is_pure=True,
                          command_prefix=prefix)
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    async def stream(messages, schemas):
        yield StreamEvent(kind="tool_call", tool_call_id="ask", tool_name="bash", tool_args_raw=json.dumps({"command": raw_command}))
        yield StreamEvent(kind="done", finish_reason="tool_calls")
    state = await run("task", stream=stream, tools=build_default_registry(str(tmp_path), bash_options=options), initial_state=state)
    store.append_step(sid, state)
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="test", workspace=str(tmp_path), bash_options=options)
    old = await app.approval_details(sid, config, store=store)
    monkeypatch.setenv("CHANGED_APPROVAL_ENV", "yes")
    new = await app.approval_details(sid, config, store=store)
    assert new["token"] != old["token"] and not calls
    with pytest.raises(ValueError):
        await app.decide_approval(sid, old["token"], "approve", config, store=store)
    assert not calls
    assert new["execution_binding"]["command"] == final_command
    async def continue_local(task, config, store, initial, **kw): return initial
    monkeypatch.setattr(app, "_execute", continue_local)
    await app.decide_approval(sid, new["token"], "approve", config, store=store)
    assert calls == [(final_command, str(tmp_path.resolve()))]
    imported = store.import_session(store.export(sid, tmp_path / "export.jsonl"))
    assert not store.pending(imported)


@pytest.mark.parametrize("width", [34, 74])
def test_five_visual_lines_and_independent_log_warning(width):
    meta = {"output": "HEAD\n" + "中文" * 100 + "\nTAIL", "full_output_path": "C:/temp/complete.log",
            "truncation": {"truncated": True, "total_lines": 20, "output_lines": 3, "last_line_partial": False}}
    body, warning = bash_output(meta, width)
    assert len(body.splitlines()) == 6 and body.endswith("TAIL") and "HEAD" not in body
    assert "complete.log" in warning and "18～20" in warning
    expanded, _ = bash_output(meta, width, expanded=True)
    assert expanded == meta["output"]


@pytest.mark.parametrize("active", [False, True])
async def test_real_inherited_pipe_idle_or_continuous_tail(tmp_path, active):
    child = tmp_path / "child.py"
    child.write_text("import time\nfrom pathlib import Path\nPath('ready').touch()\n" +
                     ("for n in range(8):\n print('PART'+str(n),flush=True)\n time.sleep(.04)\n" if active else "time.sleep(5)\n"), encoding="utf-8")
    parent = tmp_path / "parent.py"
    parent.write_text("import subprocess,sys,time\nfrom pathlib import Path\n"
                      "p=subprocess.Popen([sys.executable,'child.py'])\nPath('pid').write_text(str(p.pid))\n"
                      "while not Path('ready').exists():time.sleep(.01)\n", encoding="utf-8")
    command = shlex.join([Path(sys.executable).as_posix(), parent.as_posix()])
    started = time.monotonic()
    result = await asyncio.wait_for(create_bash_tool(str(tmp_path)).execute(command), 5)
    assert result.ok, result.content
    assert time.monotonic() - started < 3
    if active: assert "PART7" in result.meta["output"]
    if os.name == "nt":
        listing = subprocess.check_output(["tasklist", "/FI", "PID eq " + (tmp_path / "pid").read_text(), "/FO", "CSV", "/NH"])
        assert (b'","' + (tmp_path / "pid").read_bytes() + b'","') not in listing


@pytest.mark.skipif(os.name != "nt", reason="Windows Job close on application termination")
def test_application_termination_closes_owned_windows_tree(tmp_path):
    child = tmp_path / "child.py"
    child.write_text("import os,time\nfrom pathlib import Path\nPath('child.pid').write_text(str(os.getpid()))\ntime.sleep(30)\n", encoding="utf-8")
    command = shlex.join([Path(sys.executable).as_posix(), child.as_posix()])
    host = tmp_path / "host.py"
    host.write_text("import asyncio\nfrom coding_agent.host.shell.local_bash import execute_local\n"
                    f"asyncio.run(execute_local({command!r}, {str(tmp_path)!r}, on_data=lambda b: None))\n", encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(host)], cwd=tmp_path, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 5
        while not ((tmp_path / "child.pid").exists() and (tmp_path / "child.pid").read_text().isdigit()):
            assert time.monotonic() < deadline
            time.sleep(.01)
        pid = (tmp_path / "child.pid").read_text()
        process.terminate()
        process.wait(timeout=5)
        for _ in range(30):
            listing = subprocess.check_output(["tasklist", "/FI", "PID eq " + pid, "/FO", "CSV", "/NH"])
            if (b'","' + pid.encode() + b'","') not in listing: break
            time.sleep(.02)
        else: pytest.fail("owned child survived application termination")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


async def test_cancel_with_log_close_failure_still_propagates_cancel(tmp_path, monkeypatch):
    from coding_agent.host.output_accumulator import OutputAccumulator
    started = asyncio.Event()
    async def backend(command, cwd, **kw):
        await kw["on_data"](b"partial")
        started.set()
        await asyncio.Event().wait()
    close = OutputAccumulator.close
    def failed_close(self):
        close(self)
        raise OSError("injected close")
    monkeypatch.setattr(OutputAccumulator, "close", failed_close)
    tool = create_bash_tool(str(tmp_path), options=BashOptions(operations=backend))
    task = asyncio.create_task(tool.execute("echo hi"))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError) as error:
        await task
    assert any("收尾失败" in note for note in error.value.__notes__)


async def test_timeout_after_parent_exit_keeps_timeout_status(tmp_path):
    child = tmp_path / "child.py"
    child.write_text("import time\nfor n in range(500):\n print('child',flush=True)\n time.sleep(.02)\n", encoding="utf-8")
    parent = tmp_path / "parent.py"
    parent.write_text("import subprocess,sys\nsubprocess.Popen([sys.executable,'child.py'])\n", encoding="utf-8")
    command = shlex.join([Path(sys.executable).as_posix(), str(parent.as_posix())])
    result = await asyncio.wait_for(create_bash_tool(str(tmp_path)).execute(command, timeout=.3), 3)
    assert not result.ok and result.meta["timed_out"] and "child" in result.meta["output"]


def test_no_stream_keeps_log_and_complete_arguments(monkeypatch):
    from io import StringIO
    from rich.console import Console
    from agent_core.state import AgentState
    from coding_agent.host.console import render
    output = StringIO()
    monkeypatch.setattr(render, "console", Console(file=output, width=40, force_terminal=False))
    args = '{"command":"HEAD' + 'x'*100 + 'MIDDLE' + 'x'*100 + 'TAIL"}'
    state = AgentState(messages=[{"role":"assistant", "tool_calls":[{"id":"a","function":{"name":"bash","arguments":args}}]},
        {"role":"tool","tool_call_id":"a","content":"exit_code=7\n" + "body\n"*40 + "[输出已截断，完整日志：C:/temp/full.log]"}])
    render.render_state(state, show_content=False, show_bash_results=True, expanded_tools=True)
    text = output.getvalue().replace("\n", "")
    assert "full.log" in text and "MIDDLE" in text and "HEAD" in text and "TAIL" in text


@pytest.mark.skipif(os.name != "nt" or not Path("C:/Windows/System32/bash.exe").is_file(), reason="legacy WSL unavailable")
async def test_legacy_wsl_supervisor_keeps_continuous_tail(tmp_path):
    from coding_agent.host.shell.local_bash import execute_local
    child = tmp_path / "wsl_child.py"
    child.write_text("import time\nfor n in range(8):\n print('PART'+str(n),flush=True)\n time.sleep(.04)\n", encoding="utf-8")
    linux_path = subprocess.check_output(["C:/Windows/System32/wsl.exe", "--exec", "wslpath", "-a", str(child)], timeout=10).decode().strip()
    command = "python3 -c " + shlex.quote("import subprocess,sys,time;subprocess.Popen([sys.executable," + repr(linux_path) + "]);time.sleep(.1)")
    chunks = []
    result = await asyncio.wait_for(execute_local(command, str(tmp_path), on_data=chunks.append,
                                    shell_path="C:/Windows/System32/bash.exe", timeout=15), 20)
    assert result["exit_code"] == 0 and not result["timed_out"]
    assert b"PART7" in b"".join(chunks)
    cwd = tmp_path / "中文 space"
    cwd.mkdir()
    env = {**os.environ, "LI_AGENT_CHECK": "中文 marker"}
    env["WSLENV"] = (env.get("WSLENV", "") + ":LI_AGENT_CHECK").strip(":")
    chunks.clear()
    result = await asyncio.wait_for(execute_local('printf "%s|%s" "$LI_AGENT_CHECK" "$PWD"; exit 7',
        str(cwd), on_data=chunks.append, shell_path="C:/Windows/System32/bash.exe", env=env, timeout=15), 20)
    output = b"".join(chunks).decode()
    assert result["exit_code"] == 7 and "中文 marker" in output and "中文 space" in output


async def test_legacy_token_remains_visible_but_cannot_authorize_new_context(tmp_path):
    from tests.coding_agent.test_approval import paused
    from coding_agent.host.shell.local_bash import resolve_bash
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    original = store.load(sid)
    legacy = store.approval(sid, str(resolve_bash(None)))
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="test", workspace=str(tmp_path))
    details = await app.approval_details(sid, config, store=store)
    assert details["legacy_token"] == legacy["token"]
    assert details["token"] != legacy["token"] and details["legacy_review_required"]
    with pytest.raises(ValueError):
        await app.decide_approval(sid, legacy["token"], "approve", config, store=store)
    assert store.load(sid) == original and not (tmp_path / "approved.txt").exists()


async def test_real_injected_local_operations_honors_final_context(tmp_path):
    from coding_agent.host.shell.local_bash import create_local_bash_operations
    from coding_agent.host.shell.local_bash import resolve_bash
    cwd = tmp_path / "actual cwd"
    cwd.mkdir()
    def hook(context):
        return {**context, "cwd": str(cwd), "env": {**context["env"], "CHECK": "中文"}}
    operations = create_local_bash_operations(shell_path=str(resolve_bash(None)))
    options = BashOptions(operations=operations, command_prefix="export PREFIX=once",
                          spawn_hook=hook, spawn_hook_is_pure=True)
    result = await create_bash_tool(str(tmp_path), options=options).execute('printf "%s|%s|" "$PREFIX" "$CHECK"; pwd')
    assert result.ok and result.meta["output"].startswith("once|中文|")
    assert "actual cwd" in result.meta["output"]
