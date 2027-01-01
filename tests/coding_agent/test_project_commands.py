"""公共项目命令分发与跨会话检查。"""

import asyncio
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
import re

from prompt_toolkit.application import create_app_session
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
import pytest
from rich.console import Console

from coding_agent.host import runtime as app
from coding_agent.host import requests
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.entry.run_input import RunInput
from coding_agent.host.config import Config
from coding_agent.host.command_index import COMMAND_NAMES
from coding_agent.host.session.store import SessionStore
from tests.coding_agent.harness.test_presets import host
from tests.coding_agent.test_chat import script_input


def test_project_commands_reserved_and_only_suggested_when_idle():
    def names(running):
        completer = chat.CommandCompleter(lambda: running)
        return {c.text for c in completer.get_completions(Document("/"), CompleteEvent())}

    assert {"memory", "knowledge"} <= COMMAND_NAMES
    assert {"/memory", "/knowledge"} <= names(False)
    assert not {"/memory", "/knowledge"} & names(True)


def test_project_commands_cannot_be_queued_as_chat_messages():
    inputs = RunInput()
    notices = []
    inputs.notify = notices.append
    inputs.accept("/steer /memory propose private")
    inputs.accept("/follow /knowledge ask private")
    assert not inputs.steering and not inputs.followups
    assert len(notices) == 2 and "private" not in str(notices)


async def test_commands_keep_local_state_separate_and_clear_on_switch(host, monkeypatch):
    seen, states = [], {}

    def handler(command):
        async def manage(raw_arg, *, config, store, session_id, temporary, state):
            assert temporary and session_id is None and config.workspace == host.workspace
            seen.append((command, raw_arg, state.get("pending")))
            states[command] = state
            state["pending"] = raw_arg
            return "ok"
        return manage

    monkeypatch.setattr(chat, "project_manager", handler)
    script_input(monkeypatch, "/memory save a  b", "/knowledge search a", "/memory confirm",
                 "/new", "/knowledge search b", "/memory save c", "/plan on", "/memory list", "/exit")
    await chat.chat(host, temporary=True)
    assert seen == [
        ("/memory", "save a  b", None), ("/knowledge", "search a", None),
        ("/memory", "confirm", "save a  b"), ("/knowledge", "search b", None),
        ("/memory", "save c", None), ("/memory", "list", None),
    ]
    assert all(not state for state in states.values())


@pytest.mark.parametrize("stopped", [False, True])
async def test_never_submit_private_command_as_prompt(host, monkeypatch, capsys, stopped):
    if stopped:
        (Path.home() / ".coding-agent/STOP").touch()
    monkeypatch.setattr(chat, "project_manager", lambda _: pytest.fail("不得执行项目命令"))
    monkeypatch.setattr(chat, "run_task", lambda *_a, **_kw: pytest.fail("不得转交模型"))
    tail = " hidden" if stopped else " hidden\nmore"
    script_input(monkeypatch, "/memory" + tail, "/knowledge" + tail,
                 "/steer /memory propose hidden\nmore", "/follow\n/knowledge ask hidden", "/exit")
    await chat.chat(host)
    text = capsys.readouterr().out
    assert ("已停用" if stopped else "单行") in text
    assert "hidden" not in text


@pytest.mark.parametrize("full_screen", [False, True])
async def test_command_feedback_in_both_chats(host, monkeypatch, full_screen):
    async def manage(raw_arg, **kwargs):
        if raw_arg == "bad":
            raise ValueError("LOCAL_ERROR")
        return "LOCAL_OK"

    monkeypatch.setattr(chat, "project_manager", lambda command: manage)
    monkeypatch.setenv("TERM", "xterm-256color")
    screen, history = StringIO(), StringIO()
    monkeypatch.setattr(chat, "console", Console(file=history, width=140, force_terminal=True, color_system=None))
    output = Vt100_Output(screen, lambda: Size(rows=45, columns=140), term="xterm-256color", enable_cpr=False)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        task = asyncio.create_task(chat.chat(host, full_screen=full_screen))
        try:
            async with asyncio.timeout(15):
                for command, marker in [("/memory bad", "LOCAL_ERROR"), ("/knowledge", "LOCAL_OK")]:
                    pipe.send_text(command + "\r")
                    while marker not in screen.getvalue() + history.getvalue():
                        if task.done():
                            await task
                            pytest.fail("命令返回前 Chat 已结束")
                        await asyncio.sleep(.02)
                pipe.send_text("/exit\r")
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_temporary_index_survives_command_error_but_not_new_chat(host, monkeypatch, capsys):
    root = Path(host.workspace) / "project"
    root.mkdir()
    (root / "guide.md").write_text("发布回退前检查构建编号。", encoding="utf-8")
    monkeypatch.setattr(requests, "configured_stream", lambda *_: pytest.fail("本地检索不能发请求"))

    class Script:
        commands = iter(["/knowledge preview guide.md", None, "/knowledge index invalid",
                         "/permissions", "/model", "/plan", "/plugins", "/plugins doctor",
                         "/knowledge search 回退", "/new", "/knowledge search 回退", "/exit"])

        async def prompt_async(self, **kwargs):
            command = next(self.commands)
            if command is not None:
                return command
            output = capsys.readouterr().out
            return re.search(r"/knowledge index [0-9a-f]{8}", output)[0]

    monkeypatch.setattr(chat, "new_prompt", Script)
    await chat.chat(host.for_workspace(root), temporary=True)
    output = capsys.readouterr().out
    assert "确认码无效" in output
    assert output.count("构建编号") == 1 and "未找到可用依据" in output
    assert not (Path.home() / ".coding-agent/knowledge").exists()


def memory_config(config, root):
    (root / ".git").mkdir(parents=True)
    (Path.home() / ".coding-agent/settings.json").write_text(
        json.dumps({"memoryProjects": {str(root): True}}))
    return replace(config.for_workspace(root), enabled_plugins=("builtin.memory",),
                   allowed_tools=("memory",), no_skills=True, use_summary=False, max_steps=2,
                   model_max_retries=0)


@pytest.mark.parametrize("after_record", [False, True])
async def test_forget_after_assembly_blocks_request(host, monkeypatch, after_record):
    from coding_agent.plugins.memory import commands as memory

    config = memory_config(host, Path(host.workspace) / "project")
    store = SessionStore(config.session_dir)
    editor = app.new_delegation_parent(config, store)
    options = dict(config=config, store=store, session_id=editor, temporary=False, state={})

    async def accept(command):
        preview = await memory.manage(command, **options)
        await memory.manage(re.search(r"confirm [0-9a-f]{8}", preview)[0], **options)

    await accept("propose 测试使用 uv")
    deleted = False

    async def forget():
        nonlocal deleted
        await accept("forget 测试使用 uv")
        deleted = True

    async def observe(event):
        if not after_record and event.kind == "turn_start":
            await forget()

    if after_record:
        record = store.record_request

        def delete_before_transport(*args):
            record(*args)
            asyncio.run(forget())

        monkeypatch.setattr(store, "record_request", delete_before_transport)

    monkeypatch.setattr(app.requests, "stream_chat", lambda *_a, **_kw: pytest.fail("不应发送已遗忘的笔记"))
    result = await app.run_task("检查", config, store=store, on_event=observe)
    assert deleted and result.session_id != editor
    assert result.stop_reason == ("model_error:PermissionError" if after_record else "plugin_denied")


async def test_live_chat_keeps_local_search_out_of_memory_proposal(tmp_path, monkeypatch, capsys):
    """在子任务管理创建的父会话中检索，再用一轮真实对话触发记忆候选。"""
    if not os.environ.get("AGENT_API_KEY", "").strip():
        pytest.skip("需要真实 API 配置")
    from coding_agent.plugins.memory import project as memory

    home, root = tmp_path / "home", tmp_path / "project"
    (home / ".coding-agent").mkdir(parents=True)
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(root)
    cfg = Config.from_env(workspace=str(root), session_dir=str(tmp_path / "sessions"),
                          trust_project_resources=False, trust_project_extensions=False)
    config = replace(memory_config(cfg, root), allowed_tools=("memory", "read"),
                     enabled_plugins=("builtin.memory", "builtin.filesystem", "builtin.knowledge"), max_model_requests=1)
    store = SessionStore(config.session_dir)
    parent = app.new_delegation_parent(config, store)
    (root / "guide.md").write_text("发布回退代号 LOCAL_ONLY_738。", encoding="utf-8")
    original = app.requests.stream_chat
    prompt = "以后本项目使用 uv 运行测试，请仅回复收到且不调用工具"
    requests = []

    async def observe(messages, schemas, **kwargs):
        assert not requests and prompt in str(messages)
        assert "LOCAL_ONLY_738" not in str(messages) and "/knowledge" not in str(messages)
        requests.append(True)
        async for event in original(messages, schemas, **kwargs):
            yield event

    class Script:
        commands = iter(["/knowledge preview guide.md", None, "/knowledge search 回退",
                         "/memory auto on", prompt, "/memory reject", "/exit"])

        async def prompt_async(self, **kwargs):
            command = next(self.commands)
            if command is not None:
                return command
            return re.search(r"/knowledge index [0-9a-f]{8}", capsys.readouterr().out)[0]

    monkeypatch.setattr(app.requests, "stream_chat", observe)
    monkeypatch.setattr(chat, "new_prompt", Script)
    await chat.chat(config, session_id=parent)
    output = capsys.readouterr().out
    assert len(requests) == 1 and store.load(parent).finished
    assert "LOCAL_ONLY_738" in output and "LOCAL_ONLY_738" not in str(store.load(parent).messages)
    assert re.search(r"/memory confirm [0-9a-f]{8}", output)
    assert "已丢弃候选" in output and not memory.load(config).entries
