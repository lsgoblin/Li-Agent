"""UI-06 剩余输入能力：! / !!、图片附加、外部编辑器。"""

import asyncio
import sys
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from agent_core.state import AgentState
from agent_core.tools import ToolResult
from coding_agent.plugins.entry import terminal as cli
from coding_agent.plugins.entry import clipboard_image, editor
from coding_agent.plugins.entry.run_input import RunInput
from coding_agent.host.config import Config
from coding_agent.host.file_references import attach_workspace_files
from coding_agent.host.shell_shortcuts import (
    MAX_CONTEXT_BYTES, add_shell_entry, format_shell_context, parse_shell_shortcut,
)

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
    "0000000b4944415478da63f8cf00000301010018dd8db00000000049454e44ae426082"
)


def script_input(monkeypatch, *messages):
    class Script:
        async def prompt_async(self, **_kwargs):
            return next(inputs)

    inputs = iter(messages)
    monkeypatch.setattr(cli, "new_prompt", Script)


def _png(tmp_path):
    path = tmp_path / "pixel.png"
    path.write_bytes(PNG_BYTES)
    return path


# ------------------------------- ! / !! -------------------------------- #
def test_parse_shell_shortcut_only_at_start():
    assert parse_shell_shortcut("!echo hi") == ("context", "echo hi")
    assert parse_shell_shortcut("!!echo hi") == ("local", "echo hi")
    assert parse_shell_shortcut("  !pwd  ") == ("context", "pwd")
    assert parse_shell_shortcut("普通 !echo") is None
    assert parse_shell_shortcut("/help") is None


def test_shell_context_is_bounded_and_keeps_newest():
    entries = []
    for index in range(80):
        add_shell_entry(entries, f"cmd{index}", "x" * 1000, ok=True)
    rendered = format_shell_context(entries)
    assert len(rendered.encode("utf-8")) <= MAX_CONTEXT_BYTES + 64
    assert entries and entries[-1]["command"] == "cmd79"


def test_attach_workspace_files_ignores_shell_context(tmp_path):
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    shell = format_shell_context([{"command": "echo @missing", "output": "@missing", "ok": True}])
    raw = shell + "看 @a.txt"
    attached = attach_workspace_files(raw, raw, str(tmp_path))
    assert '<file path="a.txt">' in attached
    assert "missing" in attached


def test_run_input_refuses_shell_shortcut_while_running(capsys):
    inputs = RunInput()
    inputs.accept("!echo hi")
    assert not inputs.steering and not inputs.followups
    assert "不执行" in capsys.readouterr().out
    inputs.accept("/follow !echo hi")
    assert not inputs.followups


# ------------------------------- 图片附加 ------------------------------- #
def test_clipboard_image_reports_unsupported_platform(monkeypatch):
    monkeypatch.setattr(clipboard_image, "os", SimpleNamespace(name="posix"))
    with pytest.raises(ValueError, match="仅支持 Windows"):
        clipboard_image.load_clipboard_image()


def test_clipboard_image_reports_no_image(monkeypatch):
    monkeypatch.setattr(clipboard_image, "os", SimpleNamespace(name="nt"))

    class Completed:
        returncode = 3
        stderr = "no-image"
        stdout = ""

    monkeypatch.setattr(clipboard_image.subprocess, "run", lambda *a, **k: Completed())
    with pytest.raises(ValueError, match="没有图片"):
        clipboard_image.load_clipboard_image()


async def test_chat_attaches_image_and_keeps_it_out_of_text(monkeypatch, tmp_path, capsys):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"),
                    image_models=("test-model",))
    calls = []

    async def fake_run_task(task, config, *, store=None, images=None, **_kwargs):
        calls.append((task, images))
        sid = store.new_session(task, workspace=str(tmp_path),
                                images=[item.to_record() for item in images] if images else None)
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        return state

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    image = _png(tmp_path)
    script_input(monkeypatch, f'/image "{image}"', "看这张图", "/exit")
    await cli.chat(config)
    assert len(calls) == 1
    task, images = calls[0]
    assert task == "看这张图" and images and images[0].mime == "image/png"
    assert "[图片" not in task
    assert "已附加图片" in capsys.readouterr().out


async def test_chat_refuses_image_when_model_unsupported(monkeypatch, tmp_path, capsys):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    calls = []

    async def fake_run_task(task, config, *, store=None, images=None, **_kwargs):
        calls.append(images)
        sid = store.new_session(task, workspace=str(tmp_path))
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        return state

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    image = _png(tmp_path)
    script_input(monkeypatch, f"/image {image}", "看这张图", "/exit")
    await cli.chat(config)
    assert calls == [None]
    output = capsys.readouterr().out
    assert "未确认支持图片" in output and "已附加图片" not in output


async def test_chat_bang_injects_context_and_bang_bang_stays_local(monkeypatch, tmp_path, capsys):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    calls = []

    async def fake_execute(command, **_kwargs):
        return ToolResult(True, f"exit_code=0\nOUT:{command}", meta={"output": f"OUT:{command}"})

    async def fake_run_task(task, config, *, store=None, images=None, **_kwargs):
        calls.append(task)
        sid = store.new_session(task, workspace=str(tmp_path))
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        return state

    monkeypatch.setattr(cli, "execute_bash", fake_execute)
    monkeypatch.setattr(cli, "resolve_bash", lambda _path: "bash")
    monkeypatch.setattr(cli, "run_task", fake_run_task)
    script_input(monkeypatch, "!echo hi", "!!echo secret", "普通消息", "/exit")
    await cli.chat(config)
    assert len(calls) == 1
    assert calls[0].startswith("<shell_output>")
    assert "OUT:echo hi" in calls[0] and "普通消息" in calls[0]
    assert "OUT:echo secret" not in calls[0]
    output = capsys.readouterr().out
    assert "OUT:echo secret" in output
    assert "仅本地显示" in output


async def test_chat_bang_runs_real_controlled_shell_in_workspace(monkeypatch, tmp_path):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    tasks = []

    async def fake_run_task(task, config, *, store=None, images=None, **_kwargs):
        tasks.append(task)
        sid = store.new_session(task, workspace=str(tmp_path))
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        return state

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    script_input(monkeypatch, "!printf 'ok\\n'", "消息", "/exit")
    await cli.chat(config)
    assert len(tasks) == 1
    assert "exit_code=0" in tasks[0] and "ok" in tasks[0]


async def test_chat_clears_shell_context_after_run_start(monkeypatch, tmp_path):
    from agent_core.events import RunEvent

    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    tasks = []

    async def fake_execute(command, **_kwargs):
        return ToolResult(True, f"exit_code=0\nOUT:{command}", meta={"output": f"OUT:{command}"})

    def started(sid, on_event):
        if on_event is not None:
            on_event(RunEvent("run_start", "r", 1, sid, 0,
                              {"model": "test-model", "tokens_in": 0, "tokens_out": 0}))

    async def fake_run_task(task, config, *, store=None, on_event=None, images=None, **_kwargs):
        tasks.append(task)
        sid = store.new_session(task, workspace=str(tmp_path))
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        started(sid, on_event)
        return state

    async def fake_submit_turn(sid, prompt, config, *, store=None, on_event=None, images=None, **_kwargs):
        tasks.append(prompt)
        state = store.load(sid)
        state.finished, state.stop_reason = True, "done"
        store.append_step(sid, state)
        started(sid, on_event)
        return state

    monkeypatch.setattr(cli, "execute_bash", fake_execute)
    monkeypatch.setattr(cli, "resolve_bash", lambda _path: "bash")
    monkeypatch.setattr(cli, "run_task", fake_run_task)
    monkeypatch.setattr(cli, "submit_turn", fake_submit_turn)
    script_input(monkeypatch, "!echo one", "消息一", "消息二", "/exit")
    await cli.chat(config)
    assert len(tasks) == 2
    assert "OUT:echo one" in tasks[0]
    assert "OUT:echo one" not in tasks[1]


async def test_chat_bang_requires_approval_without_executing(monkeypatch, tmp_path, capsys):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    called = []

    async def fake_execute(command, **_kwargs):
        called.append(command)
        return ToolResult(False, "该命令需要人工审批，尚未执行。",
                          meta={"decision": "ask", "requires_approval": True})

    monkeypatch.setattr(cli, "execute_bash", fake_execute)
    monkeypatch.setattr(cli, "resolve_bash", lambda _path: "bash")
    script_input(monkeypatch, "!rm -rf x", "/exit")
    await cli.chat(config)
    assert called == ["rm -rf x"]
    assert "需要审批，未执行" in capsys.readouterr().out


# ------------------------------- 外部编辑器 ----------------------------- #
def test_resolve_editor_prefers_visual_then_editor(monkeypatch):
    monkeypatch.setenv("VISUAL", "visual-editor")
    monkeypatch.setenv("EDITOR", "editor-command")
    assert editor.resolve_editor() == "visual-editor"
    monkeypatch.delenv("VISUAL")
    assert editor.resolve_editor() == "editor-command"


async def test_real_prompt_external_editor_returns_to_buffer(monkeypatch, tmp_path):
    monkeypatch.setenv("TERM", "xterm")
    script = tmp_path / "fake_editor.py"
    script.write_text(
        "import pathlib, sys\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "p.write_text(p.read_text(encoding='utf-8') + '\\n外部编辑', encoding='utf-8')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("EDITOR", f"{sys.executable} {script}")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        task = asyncio.create_task(prompt.prompt_async())
        pipe.send_text("原文")
        await asyncio.sleep(0.05)
        pipe.send_text("\x18\x05")
        for _ in range(200):
            if prompt.default_buffer.text.endswith("外部编辑"):
                break
            await asyncio.sleep(0.02)
        assert prompt.default_buffer.text == "原文\n外部编辑"
        assert not task.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(task, 5) == "原文\n外部编辑"


async def test_open_in_editor_returns_text_without_submitting(monkeypatch, tmp_path):
    script = tmp_path / "fake_editor.py"
    script.write_text(
        "import pathlib, sys\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "p.write_text(p.read_text(encoding='utf-8') + '\\n外部编辑', encoding='utf-8')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("EDITOR", f"{sys.executable} {script}")

    async def immediate(func):
        return func()

    monkeypatch.setattr(editor, "run_in_terminal", immediate)

    class Buffer:
        text = "原文"
        document = Document("原文", 2)

    buffer = Buffer()
    notes = []
    await editor.open_in_editor(buffer, notes.append)
    assert buffer.document.text == "原文\n外部编辑"
    assert notes and "返回输入区" in notes[0]
