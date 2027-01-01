"""HAR-13 真实聊天输入、插件生命周期与无交互宿主。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

import pytest
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from agent_core.tools import ToolResult
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.entry.plugin_ui import ChatPluginUI
from coding_agent.host.console.status import ChatStatus
from coding_agent.host.extensions import WorkspaceExtensions, refresh_chat_extension
from coding_agent.host.ui_settings import DEFAULT_UI
from coding_agent.sdk import AgentSession, Config
from tests.coding_agent.test_rpc import make_server, records, text_stream


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    entry = home / ".coding-agent/plugins/ui"
    entry.parent.mkdir(parents=True)
    grants = ("ui", "commands", "events")
    entry.with_suffix(".json").write_text(json.dumps(dict(id="demo", version="1", api_version=1, capabilities=grants)))
    log = tmp_path / "answers"
    entry.with_suffix(".py").write_text(f"""
from pathlib import Path
def register(ctx):
    ui = ctx.ui
    def record(value):
        with Path({str(log)!r}).open("a") as stream:
            print(value, file=stream)
    ui.notify("ready")
    ui.set_status("state", "active")
    ui.set_widget("box", "widget")
    ui.register_shortcut("f9", lambda: record("key"))
    ui.register_shortcut("f4", lambda: record("conflict"))
    ui.register_tool_renderer("read", lambda result: "read " + result.content)
    async def ask(_):
        record(await ui.confirm("proceed?"))
        record(await ui.select("pick", ["one","two"]))
        record(await ui.input("message"))
    ctx.commands.register("askui", "ask", ask)
    ctx.events.on("agent_start", ask)
""")
    monkeypatch.setattr(app.requests, "stream_chat", text_stream("ok"))
    config = Config(api_key="secret", base_url="http://127.0.0.1:1", model="test", workspace=str(tmp_path),
                    session_dir=str(tmp_path / "sessions"), plugin_grants={"user:demo": grants},
                    trust_project_extensions=True)
    return config, log


@pytest.mark.parametrize("full", [False, True])
async def test_chat_pipe(plugin, monkeypatch, full):
    config, log = plugin
    monkeypatch.setattr(chat, "console", Console(force_terminal=True, width=100))
    monkeypatch.setattr(sys, "stdin", type("TTY", (), {"isatty": lambda self: True})())
    answers = iter(["\x1b[20~", "/askui\r", "y\r", "2\r", "hello\r", "/askui\r", "\x03", "0\r", "\x03", "/exit\r"])
    original = PromptSession.prompt_async
    captured = []

    async def drive(self, *args, **kwargs):
        if hasattr(self, "_transcript"):
            captured.append(self.key_bindings)
        pipe.send_text(next(answers))
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(PromptSession, "prompt_async", drive)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        await asyncio.wait_for(chat.chat(config, full_screen=full), 5)
    assert log.read_text().splitlines() == ["key", "True", "two", "hello", "False", "None", "None"]
    assert captured and not any(b.keys == ("f9",) for b in captured[-1].bindings)


async def test_cleanup_and_render(plugin):
    config, _ = plugin
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=Path(config.workspace),
                                      reserved_commands=(), reload=True)
    notes = []
    host = ChatPluginUI(notes.append)
    status = ChatStatus(config)
    status.plugin_ui = host
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = chat.new_prompt()
        host.attach(group, prompt, DEFAULT_UI, False)
        ui = group.plugins["demo"].ui
        assert "active" in status.text() and "widget" in status.text()
        assert "f9" in host.shortcuts and "f4" not in host.shortcuts
        assert any("冲突" in n for n in notes) and "[demo] ready" in notes
        ui.set_widget("box", None)
        assert "widget" not in status.text()
        data = dict(tool_name="read", result=ToolResult(ok=True, content="secret"))
        host.render(data)
        assert "secret" not in notes[-1] and "read" in notes[-1]

        def bad(result):
            result.meta["changed"] = True
            raise RuntimeError()
        ui.register_tool_renderer("bad", bad)
        host.attach(group, prompt, DEFAULT_UI, False)
        host.render(dict(data, tool_name="bad"))
        assert not data["result"].meta and "失败" in notes[-1]
        group, _ = refresh_chat_extension(group, replace(config, plugin_grants={}), root=Path(config.workspace),
                                          reserved_commands=(), reload=True)
        host.attach(group, prompt, DEFAULT_UI, False)
        assert ui.closed and not host.renderers and not host.shortcuts and "active" not in status.text()
        assert not await ui.confirm("stale")
        host.close()


async def test_sdk_rpc_no_terminal(plugin, tmp_path, monkeypatch, capsys):
    config, log = plugin
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_MODEL", "test")
    monkeypatch.setenv("AGENT_BASE_URL", config.base_url)
    assert (await asyncio.wait_for(AgentSession(config).submit("sdk"), 3)).finished
    server, out = make_server(tmp_path)
    server.config = config
    await server._handle_line(b'{"id":1,"type":"submit","message":"rpc"}\n')
    await asyncio.wait_for(server._run.task, 3)
    assert records(out) and "ready" not in out.getvalue().decode()
    assert log.read_text().splitlines() == ["False", "None", "None"] * 2
    assert "ready" not in capsys.readouterr().out


async def test_non_tty(plugin, monkeypatch):
    config, log = plugin
    monkeypatch.setattr(chat, "console", Console(force_terminal=False))
    class Script:
        commands = iter(["/askui", "/exit"])

        async def prompt_async(self):
            return next(self.commands)
    monkeypatch.setattr(chat, "new_prompt", Script)
    await asyncio.wait_for(chat.chat(config), 3)
    assert log.read_text().splitlines() == ["False", "None", "None"]


async def test_running_turn_asks_without_consuming_steering(plugin, monkeypatch):
    from coding_agent.plugins.entry.run_input import RunInput
    config, log = plugin
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=Path(config.workspace),
                                      reserved_commands=(), reload=True)
    host = ChatPluginUI(lambda _: None)
    original = PromptSession.prompt_async
    answers = iter(["yes", "1", "reply"])

    async def drive(self, *args, **kwargs):
        if self is not prompt:
            pipe.send_text(next(answers) + "\r")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(PromptSession, "prompt_async", drive)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = chat.new_prompt()
        host.attach(group, prompt, DEFAULT_UI, False)
        inputs = RunInput()

        async def run():
            while not prompt.app.is_running:
                await asyncio.sleep(0)
            return await app.run_task("probe", config, extension_runtime=group)

        try:
            assert (await asyncio.wait_for(inputs.run(run(), prompt), 5)).finished
            assert not inputs.steering and not inputs.followups
            assert log.read_text().splitlines() == ["True", "one", "reply"]
        finally:
            group.cleanup()
            host.close()
