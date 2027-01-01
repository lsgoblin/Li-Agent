"""聊天输出预留、服务端截断与接续的终端及 HTTP/SSE 回归。"""

import asyncio
import shlex
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host import main as cli
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from test_retry_loopback import LoopbackModel, text_response, tool_response


class TerminalOutput(Vt100_Output):
    def get_rows_below_cursor_position(self):
        return self.get_size().rows


@pytest.fixture
def environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    for key, value in {
        "AGENT_MODEL": "test-model", "AGENT_API_KEY": "synthetic-local-key",
        "AGENT_BASE_URL": "http://127.0.0.1:1", "AGENT_WORKSPACE": str(tmp_path),
        "AGENT_SESSION_DIR": str(tmp_path / "saved sessions"), "NO_PROXY": "127.0.0.1",
        "TERM": "xterm-256color",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("AGENT_CONTEXT_TOKEN_BUDGET", "AGENT_MAX_OUTPUT_TOKENS", "AGENT_CONTEXT_SAFETY_MARGIN"):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


@pytest.mark.parametrize("full_screen", [False, True])
@pytest.mark.parametrize("finish", ["stop", "length"])
@pytest.mark.parametrize("total", [None, 1_000_000])
def test_chat_omits_output_cap_across_tasks_and_resume(environment, monkeypatch, full_screen, finish, total):
    if total is not None:
        monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", str(total))
    store = SessionStore(environment / "saved sessions")
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    monkeypatch.setattr(chat_cli, "console", Console(file=StringIO(), force_terminal=True, width=100))
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    create_prompt = chat_cli.new_prompt
    prompt = None
    stop_reason = "model_length" if finish == "length" else "done"
    recorded_requests = []

    def capture_prompt(*args, **kwargs):
        nonlocal prompt
        prompt = create_prompt(*args, **kwargs)
        return prompt

    async def choose_start(config, configure_workspace):
        return configure_workspace(config.workspace), config.model

    async def tty_chat(config, **options):
        output = TerminalOutput(StringIO(), lambda: Size(rows=24, columns=100),
                               term="xterm-256color", enable_cpr=False)
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
            task = asyncio.create_task(chat_cli.chat(config, **options))

            async def wait_for_step(step, reason, *, want_hint=False):
                async with asyncio.timeout(6):
                    while True:
                        if task.done():
                            task.result()
                            pytest.fail("聊天在保存输出前退出")
                        app = prompt.app if prompt is not None else None
                        idle_prompt = (app is not None and app.is_running and not app.is_done
                                       and getattr(prompt, "_stop_running", None) is None)
                        screen = app.renderer.last_rendered_screen if idle_prompt else None
                        if screen is not None:
                            frame = "\n".join("".join(screen.data_buffer[y][x].char for x in range(100))
                                              for y in range(screen.height))
                            ids = store.list_sessions()
                            hint_visible = not want_hint or "本次输出上限由服务端决定" in frame
                            if (ids and (state := store.load(ids[0])).step == step and state.stop_reason == reason
                                    and hint_visible and "输出预留 32,000" in frame):
                                recorded_requests.append(store.last_request(ids[0]))
                                return
                        await asyncio.sleep(0.01)

            try:
                prompt_text = "检查项目版本" if finish == "length" else "请写一篇至少 1.2 万字的详细报告"
                pipe.send_text(prompt_text + "\r")
                await wait_for_step(1, stop_reason, want_hint=finish == "length")
                pipe.send_text("/resume\r" if finish == "length" else "用一句话总结\r")
                await wait_for_step(2, "done")
                pipe.send_text("/exit\r")
                await asyncio.wait_for(task, 5)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    monkeypatch.setattr(chat_cli, "new_prompt", capture_prompt)
    monkeypatch.setattr(chat_cli, "choose_start", choose_start)
    monkeypatch.setattr(cli, "chat", tty_chat)
    args = ["chat", "--workspace", str(environment), "--no-skills"]
    if full_screen:
        args.append("--full-screen")
    with LoopbackModel([text_response("测试回复", finish_reason=finish), text_response("完成")]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = CliRunner().invoke(cli.app, args)
        assert result.exit_code == 0, result.output or result.exception
    assert len(server.requests) == 2
    assert all("max_tokens" not in record["body"] for record in server.requests)
    assert len(recorded_requests) == 2
    for request in recorded_requests:
        assert (request["input_budget"], request["max_output_tokens"], request["output_token_reserve"]) == (
            (total or 100_000) - 36_000, None, 32_000,
        )
        assert request["budget_sources"]["max_output_tokens"] == "服务端决定"
        assert request["budget_sources"]["output_token_reserve"] == "会话默认输出预留"


def test_custom_input_budget_uses_chat_output_reserve(environment, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "41000")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    config = Config.from_env(for_chat=True)
    assert (config.context_token_budget, config.input_token_budget, config.max_output_tokens) == (41_000, 5_000, None)
    assert config.output_token_reserve == 32_000
    assert config.budget_sources["context_token_budget"] == "进程环境 [AGENT_CONTEXT_TOKEN_BUDGET]"
    assert Config.from_env().max_output_tokens == 4_000


@pytest.mark.parametrize("command", [["chat"], ["resume", "session-id"]])
def test_conversation_cli_rejects_removed_output_option(command):
    result = CliRunner().invoke(cli.app, [*command, "--output-tokens", "32000"])
    assert result.exit_code == 2 and "No such option" in result.output


def test_model_length_diagnosis_and_resume_keep_only_complete_tool_results(environment, monkeypatch):
    truncated = tool_response("incomplete-call", "write", '{"path":"incomplete.txt","content":"')
    truncated["chunks"][-1]["choices"][0]["finish_reason"] = "length"
    store = SessionStore(environment / "saved sessions")
    runner = CliRunner()
    (environment / ".env").write_text("AGENT_MAX_OUTPUT_TOKENS=5000\n", encoding="utf-8")
    # StartupEnv 注入值需要在测试后恢复。
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "")
    monkeypatch.delenv("AGENT_MAX_OUTPUT_TOKENS")
    with LoopbackModel([
        tool_response("written", "write", '{"path":"complete.txt","content":"once"}'),
        truncated, text_response("续跑完成"),
    ]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = runner.invoke(cli.app, ["run", "执行本地回归", "--no-skills", "--no-stream"])
        assert result.exit_code == 1 and "model_length" in result.output
        assert "本次输出上限 5,000 token" in result.output and "AGENT_MAX_OUTPUT_TOKENS" in result.output
        [session_id] = store.list_sessions()
        state = store.load(session_id)
        assert (state.step, state.stop_reason) == (2, "model_length")
        assert chat_cli.check_open(store, session_id) == state
        assert [message["tool_call_id"] for message in state.messages if message["role"] == "tool"] == ["written"]
        assert (environment / "complete.txt").read_text() == "once"
        assert not (environment / "incomplete.txt").exists()
        (environment / "complete.txt").write_text("changed after stop")

        diagnosis = runner.invoke(cli.app, ["diagnose", session_id, "--sessions-dir", str(store.root)])
        assert diagnosis.exit_code == 0, diagnosis.output
        assert "max_output_tokens=5000" in diagnosis.output and "input_budget=31000" in diagnosis.output
        assert ".env [AGENT_MAX_OUTPUT_TOKENS]" in diagnosis.output
        hint = next(line for line in diagnosis.output.splitlines() if line.startswith("li-agent resume "))
        command = shlex.split(hint, posix=True)
        assert command == ["li-agent", "resume", session_id, "--sessions-dir", store.root.as_posix()]
        resumed = runner.invoke(cli.app, [*command[1:], "--no-skills", "--no-stream"])
        assert resumed.exit_code == 0, resumed.output

    requests = [record["body"] for record in server.requests]
    assert [item["max_tokens"] for item in requests[:2]] == [5000, 5000]
    assert "max_tokens" not in requests[2]
    assert requests[2]["messages"] == requests[1]["messages"]
    final = store.load(session_id)
    assert final.finished and final.step == 3 and final.messages[:-1] == state.messages
    assert (environment / "complete.txt").read_text() == "changed after stop"
    assert not (environment / "incomplete.txt").exists()
    diagnosis = runner.invoke(cli.app, ["diagnose", session_id])
    assert diagnosis.exit_code == 0, diagnosis.output
    assert "max_output_tokens=未指定（由服务端决定）" in diagnosis.output
    assert "output_token_reserve=32000" in diagnosis.output and "input_budget=64000" in diagnosis.output


def test_million_run_and_resume_wire_budgets(environment, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "1000000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    store = SessionStore(environment / "saved sessions")
    runner = CliRunner()
    with LoopbackModel([text_response("partial", finish_reason="length"), text_response("done")]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        first = runner.invoke(cli.app, ["run", "task", "--no-skills", "--no-stream"])
        assert first.exit_code == 1 and "model_length" in first.output
        [sid] = store.list_sessions()
        assert store.last_request(sid)["input_budget"] == 964_000
        assert store.last_request(sid)["max_output_tokens"] is None
        resumed = runner.invoke(cli.app, ["resume", sid, "--no-skills", "--no-stream"])
        assert resumed.exit_code == 0, resumed.output
    before, after = [r["body"] for r in server.requests]
    assert "max_tokens" not in before and "max_tokens" not in after
    request = store.last_request(sid)
    assert request["input_budget"] == 964_000 and request["output_token_reserve"] == 32_000


@pytest.mark.parametrize("total,reserve,available", [(40_000, 4_000, 32_000), (100_000, 32_000, 64_000)])
def test_default_run_omits_cap_and_records_local_reserve(environment, monkeypatch, total, reserve, available):
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", str(total))
    with LoopbackModel([text_response("done")]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = CliRunner().invoke(cli.app, ["run", "task", "--no-skills", "--no-stream"])
        assert result.exit_code == 0, result.output
        assert "max_tokens" not in server.requests[0]["body"]
    store = SessionStore(environment / "saved sessions")
    [sid] = store.list_sessions()
    request = store.last_request(sid)
    assert request["max_output_tokens"] is None
    assert request["budget_sources"]["max_output_tokens"] == "服务端决定"
    assert (request["output_token_reserve"], request["input_budget"]) == (reserve, available)
