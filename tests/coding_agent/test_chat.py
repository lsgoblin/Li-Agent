import asyncio
import signal
import sys
from dataclasses import replace
from io import StringIO
from pathlib import Path
from uuid import uuid4

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console
from typer.testing import CliRunner

from agent_core.events import RunEvent
from agent_core.tools import ToolResult
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.main import app
from coding_agent.host.config import Config, ModelProfile
from coding_agent.host.session.store import SessionStore


def script_input(monkeypatch, *messages):
    class Script:
        async def prompt_async(self):
            return next(inputs)

    inputs = iter(messages)
    monkeypatch.setattr(cli, "new_prompt", Script)


async def test_multiline_keys_and_history(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        pipe.send_text("中文\nprint(1)\r")
        assert await asyncio.wait_for(prompt.prompt_async(), 5) == "中文\nprint(1)"
        def recall_after_loading():
            # 输入区启动后先加载历史，再派发按键，避免提前输入与后台加载竞争。
            prompt.default_buffer.load_history_if_not_yet_loaded()
            asyncio.get_running_loop().call_soon(pipe.send_text, "\x1b[A\r")

        assert await asyncio.wait_for(prompt.prompt_async(pre_run=recall_after_loading), 5) == "中文\nprint(1)"


def test_chat_needs_terminal():
    result = CliRunner().invoke(app, ["chat"])
    assert result.exit_code == 2
    assert "需要交互式终端" in result.output


async def test_chat_prints_a_finished_long_reply_before_next_input(monkeypatch, tmp_path):
    monkeypatch.setenv("TERM", "xterm-256color")
    scrollback = StringIO()
    screen = StringIO()
    output = Vt100_Output(screen, lambda: Size(rows=24, columns=80), term="xterm-256color", enable_cpr=False)
    monkeypatch.setattr(cli, "console", Console(file=scrollback, width=80, force_terminal=True, color_system=None))
    new_prompt = cli.new_prompt

    def capture_prompt(ui):
        nonlocal prompt
        prompt = new_prompt(ui)
        return prompt

    def frame():
        rendered = prompt.app.renderer.last_rendered_screen
        if rendered is None:
            return ""
        return "\n".join("".join(rendered.data_buffer[y][x].char for x in range(80))
                         for y in range(rendered.height))

    prompt = None
    monkeypatch.setattr(cli, "new_prompt", capture_prompt)
    lines = [f"回复第 {n:03d} 段" for n in range(1, 121)]
    tools = ToolResult(True, "\n".join(f"文件第 {n:03d} 行" for n in range(1, 41)))

    async def run_task(message, config, *, store, on_event, **kwargs):
        session = store.new_session(message, workspace=config.workspace)
        state = store.load(session)
        state.finished = True
        state.stop_reason = "done"

        def emit(kind, **data):
            on_event(RunEvent(kind, "run", 1, session, 1, data))

        emit("tool_end", tool_call_id="read", tool_name="read", skipped=False, result=tools, elapsed=0.1)
        for line in lines:
            emit("text_delta", text=line + "\n\n", message_index=1)
        emit("message_end")
        emit("run_end", stop_reason="done", persisted=True, tokens_out=100)
        return state

    async def wait_for_text(stream, text):
        async with asyncio.timeout(4):
            while text not in stream.getvalue():
                await asyncio.sleep(0.01)

    monkeypatch.setattr(cli, "run_task", run_task)
    config = Config(base_url="http://127.0.0.1:1", api_key="unused", model="test-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        task = asyncio.create_task(cli.chat(config))
        try:
            pipe.send_text("生成长回复\r")
            await wait_for_text(scrollback, lines[-1])
            before = scrollback.getvalue()
            assert [line.strip() for line in before.splitlines() if "回复第" in line] == lines
            assert before.index(lines[-1]) < before.index("运行结束")
            assert "文件第 010 行" not in before
            assert "上方还有" not in before
            async with asyncio.timeout(4):
                while not frame():
                    await asyncio.sleep(0.01)
            assert not prompt._transcript.has_visible_content()
            pipe.send_text("\x1b[18~\x0f")  # F7 打开历史，Ctrl+O 展开最近工具
            async with asyncio.timeout(4):
                while "文件第 010 行" not in frame():
                    await asyncio.sleep(0.01)
            pipe.send_text("\x1b[18~/exit\r")
            await asyncio.wait_for(task, 4)
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    assert all(scrollback.getvalue().count(line) == 1 for line in lines)
    assert "文件第 010 行" not in scrollback.getvalue()


async def test_model_catalog_lists_and_switches_configured_models_offline(monkeypatch, tmp_path, capsys):
    config = Config(
        base_url="http://127.0.0.1:1", model="primary", api_key="unused", workspace=str(tmp_path),
        session_dir=str(tmp_path / "sessions"), fallback_models=("legacy",),
        model_profiles={"vision": ModelProfile(image_input=True, reasoning_effort="high")},
        image_models=("vision",),
    )
    script_input(monkeypatch, "/model", "/model vision", "/model unknown", "/model", "/exit")
    await cli.chat(config)
    output = capsys.readouterr().out
    assert "当前模型：primary" in output
    assert "legacy · 图片未启用 · 推理级别：沿用端点默认" in output
    assert "vision · 图片已启用 · 推理级别：high" in output
    assert "当前模型：vision" in output and "模型未配置" in output
    assert SessionStore(config.session_dir).list_sessions() == []


async def test_subagents_shows_copyable_id_and_masks_environment_secrets(monkeypatch, tmp_path, capsys):
    store = SessionStore(tmp_path / "sessions")
    parent = store.new_session("parent", workspace=tmp_path)
    done = store.load(parent)
    done.messages.append({"role": "assistant", "content": "ok"})
    done.step, done.finished, done.stop_reason = 1, True, "done"
    store.append_step(parent, done)
    child = store.new_session("child", workspace=tmp_path, delegated_from=parent)
    state = store.load(child)
    state.stop_reason = "PRIVATE_TOKEN"
    store.append_step(child, state)
    monkeypatch.setenv("AGENT_API_KEY", "PRIVATE_TOKEN")
    config = Config(base_url="http://127.0.0.1:1", model="local", api_key=child[0],
                    workspace=str(tmp_path), session_dir=str(store.root))
    script_input(monkeypatch, "/subagents", f"/subagents {child}", "/exit")
    await cli.chat(config, session_id=parent)
    output = capsys.readouterr().out
    assert output.count(child + " · ") == 2
    assert "PRIVATE_TOKEN" not in output and "停止原因 [REDACTED]" in output


async def test_new_session_and_refused_open_leave_history_intact(monkeypatch, tmp_path, capsys):
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"),
                    context_token_budget=8001)
    store = SessionStore(config.session_dir)
    pending = store.new_session("旧任务", workspace=tmp_path)
    state = store.load(pending)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "tool-1", "type": "function", "function": {"name": "edit", "arguments": "{}"}},
    ]})
    store.begin_tools(pending, state)
    script_input(monkeypatch, "/help", "/open", f"/open {pending}", "第一条", "不会追加",
                 "/session", "/new", "第二条", "/exit")
    await cli.chat(config)
    output = capsys.readouterr().out
    assert "禁止自动重放" in output and "用法：/open" in output
    assert "/session" in output and "stop_reason=context_overflow" in output
    assert store.pending(pending) is not None
    users = [
        [message["content"] for message in store.load(sid).messages if message["role"] == "user"]
        for sid in store.list_sessions() if sid != pending
    ]
    assert sorted(users) == [["第一条"], ["第二条"]]


async def test_live_chat_follows_up_and_reopens(api_config, tmp_path, monkeypatch):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    target = workspace / "version.txt"
    target.write_text("version=1\n", encoding="utf-8")
    token = uuid4().hex
    config = replace(api_config, workspace=str(workspace), max_steps=8, use_summary=False)
    store = SessionStore(config.session_dir)
    first = (
        "Use edit to replace version=1 with version=2 in version.txt. "
        f"Remember this verification token for the next turn: {token}. Finish after the edit."
    )
    followup = "不调用工具。只输出我之前给出的 verification token。"
    script_input(monkeypatch, first, followup, "/exit")
    async with asyncio.timeout(90):
        await cli.chat(config)
    [session_id] = store.list_sessions()
    after_two = store.load(session_id)
    assert after_two.finished and token in after_two.messages[-1]["content"]
    assert [m["content"] for m in after_two.messages if m["role"] == "user"] == [first, followup]
    assert target.read_text(encoding="utf-8") == "version=2\n"

    reopened = "Use edit to replace version=2 with version=3 in version.txt. Finish after the edit."
    script_input(monkeypatch, "/session", "/new", f"/open {session_id}", reopened, "/exit")
    async with asyncio.timeout(90):
        await cli.chat(replace(config, workspace=str(tmp_path)), session_id=session_id)
    final = store.load(session_id)
    assert final.finished and final.messages[:len(after_two.messages)] == after_two.messages
    assert final.step > after_two.step and final.tokens_in > after_two.tokens_in
    assert [m["content"] for m in final.messages if m["role"] == "user"] == [first, followup, reopened]
    assert target.read_text(encoding="utf-8") == "version=3\n"
    assert store.list_sessions() == [session_id]


async def test_ctrl_c_waits_for_turn_cleanup_and_restores_signal_handler():
    previous = signal.getsignal(signal.SIGINT)
    cleaned = False

    async def turn():
        nonlocal cleaned
        try:
            signal.raise_signal(signal.SIGINT)
            await asyncio.Event().wait()
        finally:
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
            cleaned = True

    assert await asyncio.wait_for(cli.run_interruptibly(turn()), 5) is None
    assert cleaned
    assert signal.getsignal(signal.SIGINT) == previous


async def test_live_chat_interrupts_model_and_bash_then_returns_to_input(api_config, tmp_path, monkeypatch, capsys):
    # Direct .venv/bin/python invocations need not have python on Bash's PATH.
    import os
    from coding_agent.host.shell.bash_options import BashOptions

    def fixture_context(context):
        if context["command"] != "python job.py":
            raise ValueError("Only the interrupt fixture may run.")
        env = {k: v for k, v in context["env"].items() if k in {
            "HOME", "PATH", "LANG", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "SystemRoot", "PATHEXT"}}
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        return {**context, "env": env}

    config = replace(api_config, workspace=str(tmp_path), max_steps=5, use_summary=False,
                     allowed_tools=("bash",), bash_options=BashOptions(
                         spawn_hook=fixture_context, spawn_hook_is_pure=True))
    store = SessionStore(config.session_dir)
    marker = tmp_path / "started"
    late = tmp_path / "late"
    (tmp_path / "job.py").write_text(
        "from pathlib import Path\nimport time\n"
        "Path('started').touch()\ntime.sleep(5)\nPath('late').touch()\n", encoding="utf-8",
    )
    watch = None
    stop_model = True
    renderer = cli.StreamRenderer

    async def interrupt_started_process():
        while not marker.exists():
            await asyncio.sleep(0.02)
        signal.raise_signal(signal.SIGINT)

    class ObservedRenderer(renderer):
        def __call__(self, event):
            nonlocal watch, stop_model
            super().__call__(event)
            if stop_model and event.kind == "text_delta":
                stop_model = False
                signal.raise_signal(signal.SIGINT)
            if watch is None and event.kind == "tool_start" and event.data["tool_name"] == "bash":
                watch = asyncio.create_task(interrupt_started_process())

    monkeypatch.setattr(cli, "StreamRenderer", ObservedRenderer)
    script_input(
        monkeypatch,
        "Do not call tools. Explain sorting in at least 500 words.",
        "/session", "/new",
        "Immediately call bash once with the exact command python job.py and timeout 30. Do not use other tools.",
        "/session", "不要执行任何命令。", "/exit",
    )
    try:
        async with asyncio.timeout(90):
            await cli.chat(config)
    finally:
        if watch is not None:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)

    ids = store.list_sessions()
    assert sorted(store.load(sid, allow_pending=True).stop_reason for sid in ids) == ["cancelled", "interrupted_tools"]
    for sid in ids:
        with store.claim(sid):
            state = store.load(sid, allow_pending=True)
            assert sum(m["role"] == "user" for m in state.messages) == 1
    output = capsys.readouterr().out
    assert output.count("已停止当前任务，返回输入") == 2
    assert "工具可能已执行但结果未落盘" in output
    assert marker.exists()
    await asyncio.sleep(5)
    assert not late.exists()


def test_command_completions_have_metadata_and_scope():
    from prompt_toolkit.document import Document
    from prompt_toolkit.completion import CompleteEvent
    completer = cli.CommandCompleter()
    def names(text):
        return [c.text for c in completer.get_completions(Document(text), CompleteEvent())]
    assert names("/") == list(cli.COMMANDS)
    assert names("/mo") == ["/model"]
    for text in ("中文", "/model A", "/mo\n", "/unknown", "/session"):
        assert names(text) == []
    assert all(c.display_meta_text for c in completer.get_completions(Document("/"), CompleteEvent()))
    assert [c.text for c in cli.CommandCompleter(lambda: True).get_completions(Document("/"), CompleteEvent())] == [
        "/steer", "/follow", "/pending", "/subagents", "/exit"]


async def test_menu_enter_confirms_before_submit(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        task = asyncio.create_task(prompt.prompt_async())
        pipe.send_text("/mo")
        for _ in range(100):
            if prompt.default_buffer.complete_state:
                break
            await asyncio.sleep(0.01)
        assert prompt.default_buffer.complete_state
        pipe.send_text("\r")
        await asyncio.sleep(0.05)
        assert not task.done() and prompt.default_buffer.text == "/model"
        pipe.send_text("\r")
        assert await asyncio.wait_for(task, 3) == "/model"


async def test_menu_tab_arrows_escape_and_newline(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        async def wait_menu():
            for _ in range(100):
                if prompt.default_buffer.complete_state:
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("menu did not open")
        task = asyncio.create_task(prompt.prompt_async())
        pipe.send_text("/s")
        await wait_menu()
        pipe.send_text("\x1b[B\t")
        await asyncio.sleep(0.08)
        assert not task.done() and prompt.default_buffer.text == "/session"
        pipe.send_text(" 参数\r")
        assert await asyncio.wait_for(task,3) == "/session 参数"
        task = asyncio.create_task(prompt.prompt_async())
        pipe.send_text("/mo")
        await wait_menu()
        pipe.send_text("\x1b")
        await asyncio.sleep(1.2)
        assert prompt.default_buffer.complete_state is None
        pipe.send_text("\n中文\r")
        assert await asyncio.wait_for(task,3) == "/mo\n中文"
