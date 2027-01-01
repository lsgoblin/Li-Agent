"""通过实际输入监听器查询和停止前台组。"""

import asyncio
from io import StringIO
from pathlib import Path

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.session.store import SessionStore
from tests.coding_agent.test_delegation import configuration, user_task


@pytest.mark.parametrize("full_screen", [False, True])
async def test_chat_group_with_spaces_and_running_commands(tmp_path, monkeypatch, full_screen):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("TERM", "xterm-256color")
    cfg = configuration(tmp_path)
    store = SessionStore(cfg.session_dir)
    screen, history = StringIO(), StringIO()
    monkeypatch.setattr(cli, "console", Console(file=history, width=160, force_terminal=True, color_system=None))
    terminal = Vt100_Output(screen, lambda: Size(rows=50, columns=160), term="xterm-256color", enable_cpr=False)
    waiting, release = asyncio.Event(), asyncio.Event()

    async def stream(messages, schemas, **kwargs):
        if user_task(messages) == "wait  here":
            waiting.set()
            await asyncio.Future()
        await release.wait()
        yield StreamEvent("text_delta", text="GROUP_SUCCESS")
        yield StreamEvent("done", finish_reason="stop")

    async def shown(text):
        async with asyncio.timeout(7):
            while text not in screen.getvalue() and text not in history.getvalue():
                await asyncio.sleep(.02)

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=terminal):
        chat = asyncio.create_task(cli.chat(cfg, full_screen=full_screen))
        try:
            pipe.send_text('/subagents group start [{"item_id":"map","role":"explore","task":"wait  here"},'
                           '{"item_id":"risk","role":"review","task":"keep running"}]\r')
            await asyncio.wait_for(waiting.wait(), 7)
            parent, = [s for s in store.list_sessions() if not store.delegated_from(s)]
            gid, = store.snapshot(parent).header["delegation_groups"]
            pipe.send_text("/subagents group\r")
            await shown("未交付")
            pipe.send_text(f"/subagents group stop {gid} map\r")
            await shown("已停止并完成清理")
            release.set()
            await shown("GROUP_SUCCESS")
            pipe.send_text(f"/subagents group show {gid}\r")
            await shown("partial")
            pipe.send_text("/exit\r")
            await asyncio.wait_for(chat, 7)
            assert store.load(parent).step == 1
            view, = await app.list_groups(parent, cfg, store=store)
            assert [item["status"] for item in view["items"]] == ["cancelled", "done"]
        finally:
            release.set()
            chat.cancel()
            await asyncio.gather(chat, return_exceptions=True)
