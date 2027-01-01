import asyncio
from dataclasses import replace
from io import StringIO

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console
from rich.text import Text

import coding_agent.plugins.entry.terminal as chat_cli
from coding_agent.plugins.entry import welcome
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore


class ResizableOutput(DummyOutput):
    size = Size(rows=30, columns=120)

    def get_size(self):
        return self.size


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.01)


def screen_text(app, size):
    screen = app.renderer.last_rendered_screen
    if screen is None:
        return ""
    return "\n".join(
        "".join(screen.data_buffer[y][x].char for x in range(size.columns))
        for y in range(size.rows)
    )


def logo_size(text):
    glyphs = [(x, y) for y, line in enumerate(text.splitlines())
              for x, char in enumerate(line) if char in "█▓▒"]
    if not glyphs:
        return None
    xs, ys = zip(*glyphs)
    return max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


async def test_welcome_resizes_validates_workspace_and_selects_model(monkeypatch, tmp_path):
    monkeypatch.setenv("TERM", "xterm")
    initial = Config(
        api_key="unused", base_url="http://127.0.0.1:1", model="primary",
        fallback_models=("alternate",), workspace=str(tmp_path),
    )
    selected_path = tmp_path / "项目目录"
    selected_path.mkdir()
    configured = []

    def configure(path):
        configured.append(path)
        return replace(initial, workspace=path, max_steps=7)

    create_application = welcome.Application
    applications = []

    def remember_application(*args, **kwargs):
        app = create_application(*args, **kwargs)
        applications.append(app)
        return app

    monkeypatch.setattr(welcome, "Application", remember_application)
    output = ResizableOutput()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        task = asyncio.create_task(welcome.choose_start(initial, configure))
        await wait_until(lambda: applications and applications[0].is_running)
        app = applications[0]

        for columns, rows, expected in ((120, 30, (96, 12)), (80, 24, (72, 12)),
                                         (60, 15, (56, 7)), (38, 11, None)):
            output.size = Size(rows=rows, columns=columns)
            app.invalidate()
            await wait_until(lambda: "工作区" in screen_text(app, output.size)
                             and "primary" in screen_text(app, output.size)
                             and logo_size(screen_text(app, output.size)) == expected)
        assert "Li-Agent" in screen_text(app, output.size)

        pipe.send_text("\x15" + str(tmp_path / "missing") + "\r")
        await wait_until(lambda: "工作区不存在" in screen_text(app, output.size))
        assert not configured and not task.done()

        pipe.send_text("\x15" + str(selected_path) + "\t\x1b[B")
        await wait_until(lambda: "alternate" in screen_text(app, output.size))
        pipe.send_text("\r")
        config, model = await asyncio.wait_for(task, 3)
        assert configured == [str(selected_path.resolve())]
        assert config.workspace == str(selected_path.resolve()) and config.max_steps == 7
        assert model == "alternate"


async def test_chat_prints_brand_once_to_terminal_history(monkeypatch, tmp_path):
    monkeypatch.setenv("TERM", "xterm")
    output = ResizableOutput()
    terminal = StringIO()
    monkeypatch.setattr(chat_cli, "console", Console(
        file=terminal, force_terminal=True, color_system="truecolor", width=120, height=30,
    ))
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="primary",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"))
    original_prompt = chat_cli.new_prompt
    prompts = []

    def make_prompt(ui):
        prompt = original_prompt(ui)
        prompts.append(prompt)
        return prompt

    monkeypatch.setattr(chat_cli, "new_prompt", make_prompt)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        task = asyncio.create_task(chat_cli.chat(config))
        await wait_until(lambda: prompts and prompts[0].app.is_running)
        prompt = prompts[0]
        prompt._transcript.notice("对话记录")
        prompt.app.invalidate()
        await wait_until(lambda: "对话记录" in screen_text(prompt.app, output.size))
        assert logo_size(screen_text(prompt.app, output.size)) is None

        pipe.send_text("/new\r")
        await wait_until(lambda: len(prompts) == 2 and prompts[1].app.is_running)
        await wait_until(lambda: "你 >" in screen_text(prompts[1].app, output.size))
        assert logo_size(screen_text(prompts[1].app, output.size)) is None
        pipe.send_text("/exit\r")
        await asyncio.wait_for(task, 3)

    text = Text.from_ansi(terminal.getvalue()).plain
    assert logo_size(text) == (96, 12)
    assert text.index("▒") < text.index("对话记录") < text.index("已切换到新会话")


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
def test_new_session_publishes_workspace_and_initial_model_together(tmp_path, store_type):
    store = store_type(tmp_path / "sessions")
    session_id = store.new_session("首条消息", workspace=tmp_path, initial_model="alternate")

    assert store.workspace(session_id) == str(tmp_path.resolve())
    assert store.selected_model(session_id) == "alternate"
    assert store.load(session_id).messages[0]["content"] == "首条消息"


async def test_workspace_confirmation_after_adding_unconfigured_provider(monkeypatch, tmp_path):
    from coding_agent.host.config import StartupEnv

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_MODEL", "original")
    monkeypatch.setenv("AGENT_BASE_URL", "https://legacy.invalid/v1")
    monkeypatch.setenv("AGENT_API_KEY", "legacy-test")
    monkeypatch.delenv("LI_DEEPSEEK_KEY", raising=False)
    env = StartupEnv()
    initial = Config.from_env(env=env, workspace=str(tmp_path), for_chat=True)
    settings = tmp_path / ".coding-agent/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"providers":{"deepseek":{"protocol":"openai","baseUrl":"https://api.deepseek.com",'
                        '"apiKeyEnv":"LI_DEEPSEEK_KEY","models":{"deepseek-flash":{}}}}}')
    (tmp_path / ".env").write_text("LI_DEEPSEEK_KEY=new-test-key\n")

    def configure(path):
        return Config.from_env(env=env, workspace=path, for_chat=True)

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=ResizableOutput()):
        pipe.send_text("\r")
        selected, model = await asyncio.wait_for(welcome.choose_start(initial, configure), 3)
    assert model == "original" and selected.api_key == "legacy-test"
    with pytest.raises(ValueError, match="LI_DEEPSEEK_KEY"):
        replace(selected, model="@deepseek/deepseek-flash")
    restarted = Config.from_env(workspace=str(tmp_path), for_chat=True)
    assert replace(restarted, model="@deepseek/deepseek-flash").api_key == "new-test-key"
