"""本地终端回归，验证不限步数时共享的停止与工具保护。"""

import asyncio
import signal
from dataclasses import replace
from io import StringIO

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from agent_ai.types import StreamEvent
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError


@pytest.mark.parametrize("full_screen", [False, True])
@pytest.mark.parametrize("reason", ["cancelled", "no_progress", "interrupted_tools"])
async def test_chat_step_limit_preserves_other_stops(monkeypatch, tmp_path, full_screen, reason):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli, "console", Console(file=StringIO(), force_terminal=True, width=100))
    config = Config(api_key="unused", model="test", base_url="http://127.0.0.1:1",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"), no_skills=True)
    store = SessionStore(config.session_dir)
    requests = 0
    (tmp_path / "input.txt").write_text("stable result")

    async def interrupt(**kwargs):
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(0)
        pytest.fail("Ctrl+C did not cancel the active request")

    async def stream(messages, schemas, **kwargs):
        nonlocal requests
        requests += 1
        if reason == "cancelled":
            await interrupt()
        if reason == "interrupted_tools":
            yield StreamEvent("tool_call", tool_call_id="w", tool_name="write",
                              tool_args_raw='{"path":"output.txt","content":"test"}')
        else:
            yield StreamEvent("tool_call", tool_call_id=f"r{requests}", tool_name="read",
                              tool_args_raw='{"path":"input.txt"}')
        yield StreamEvent("done", finish_reason="tool_calls")

    get_tool = ToolRegistry.get

    def get(registry, name):
        tool = get_tool(registry, name)
        return replace(tool, execute=interrupt) if name == "write" else tool

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    monkeypatch.setattr(ToolRegistry, "get", get)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        task = asyncio.create_task(cli.chat(config, full_screen=full_screen))
        try:
            pipe.send_text("task\r")
            async with asyncio.timeout(5):
                while True:
                    if task.done():
                        task.result()
                        pytest.fail("chat exited before saving the stop")
                    ids = store.list_sessions()
                    if ids and store.load(ids[0], allow_pending=True).stop_reason == reason:
                        sid = ids[0]
                        break
                    await asyncio.sleep(0.01)
            pipe.send_text("/exit\r")
            await asyncio.wait_for(task, 5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    assert requests == (config.no_progress_limit if reason == "no_progress" else 1)
    assert store.last_request(sid)["max_steps"] is None
    if reason == "no_progress":
        with pytest.raises(ValueError, match="禁止自动恢复.*no_progress"):
            await app.resume_task(sid, config, store=store)
    elif reason == "interrupted_tools":
        with pytest.raises(UncertainSessionError, match="禁止自动重放"):
            await app.resume_task(sid, config, store=store)
        assert not (tmp_path / "output.txt").exists()
