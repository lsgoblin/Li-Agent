"""验证迁移后的 run 子命令、参数传递和退出码。"""

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from agent_core.state import AgentState
from coding_agent.host import main as cli

runner = CliRunner()


@pytest.mark.parametrize("finished,exit_code", [(True, 0), (False, 1)])
@pytest.mark.parametrize("stream_option", [[], ["--no-stream"]])
def test_run_command_passes_workspace_and_reports_result(
    monkeypatch, tmp_path, finished, exit_code, stream_option
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")

    async def fake_run_task(task, config, *, on_event=None):
        assert task == "修复测试"
        assert config.workspace == "repo"
        assert callable(on_event)  # no-stream 也要显示技能来源/失败诊断。
        return AgentState(
            finished=finished, stop_reason="test", step=2, tokens_in=10, tokens_out=5
        )

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    monkeypatch.setattr(cli, "sys", SimpleNamespace())
    result = runner.invoke(
        cli.app, ["run", "修复测试", "--workspace", "repo", *stream_option], input=b"\xff"
    )
    assert result.exit_code == exit_code
    assert "stop_reason=test steps=2" in result.output
    assert "tokens in=10 out=5" in result.output


@pytest.mark.parametrize("args", [["--file", "任务 说明.txt"], ["--stdin"], []])
def test_run_command_preserves_utf8_input(monkeypatch, tmp_path, args):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    task = " \t检查文件\r\n第二行\n结尾  \n"
    encoded = task.encode("utf-8-sig")
    (tmp_path / "任务 说明.txt").write_bytes(encoded)

    async def fake_run_task(received, config, *, on_event):
        assert received == task
        assert config.workspace == "repo"
        return AgentState(finished=True, stop_reason="done", step=1)

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    if "--file" in args:
        # Neither probing nor reading stdin is needed when the file was selected.
        monkeypatch.setattr(cli, "sys", SimpleNamespace())
    result = runner.invoke(cli.app, ["run", *args, "-w", "repo", "--no-stream"], input=encoded)
    assert result.exit_code == 0, (result.output, result.exception)
    assert "stop_reason=done steps=1" in result.stdout
    assert not result.stderr


@pytest.mark.parametrize(
    "args,data,message",
    [
        (["任务", "--file", "missing.txt"], None, "只能选择一种"),
        (["任务", "--stdin"], b"text", "只能选择一种"),
        (["--file", "missing.txt", "--stdin"], b"text", "只能选择一种"),
        (["--file", "missing.txt"], None, "无法读取任务文件"),
        (["--file", "."], None, "无法读取任务文件"),
        (["--file", "bad.txt"], None, "任务文件包含无效的 UTF-8"),
        (["--file", "empty.txt"], None, "任务文件为空或仅含空白"),
        ([""], b"ignored", "TASK为空或仅含空白"),
        (["--stdin"], b"\xff", "stdin包含无效的 UTF-8"),
        (["--stdin"], b" \t\r\n", "stdin为空或仅含空白"),
        ([], b"", "stdin为空或仅含空白"),
    ],
)
def test_run_command_rejects_invalid_input_before_loading_config(
    monkeypatch, tmp_path, args, data, message
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "bad.txt").write_bytes(b"\xff")
    (tmp_path / "empty.txt").write_bytes(b"")
    monkeypatch.setattr(cli.Config, "from_env", lambda: pytest.fail("输入错误时不应读取配置"))

    result = runner.invoke(cli.app, ["run", *args], input=data)

    assert result.exit_code == 2
    assert message in result.stderr
    assert not result.stdout


@pytest.mark.parametrize(
    "args,message",
    [([], "缺少任务"), (["--stdin"], "--stdin 需要管道或重定向输入")],
)
def test_run_command_does_not_read_from_tty(monkeypatch, args, message):
    stdin = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=stdin))
    monkeypatch.setattr(cli.Config, "from_env", lambda: pytest.fail("输入错误时不应读取配置"))

    result = runner.invoke(cli.app, ["run", *args])

    assert result.exit_code == 2
    assert message in result.stderr
    assert not result.stdout


def test_run_command_executes_real_task(api_config, tmp_path) -> None:
    expected = "[red]CLI-ANSWER[/red] :smile:"
    result = runner.invoke(cli.app, [
        "run", f"Do not use tools. Reply with exactly this text: {expected}",
        "--workspace", str(tmp_path),
    ])
    assert result.exit_code == 0, result.output
    assert "stop_reason=done steps=1" in result.output
    assert "tokens in=" in result.output
    assert expected in result.output
    assert result.output.count(expected) == 1
    assert "[等待模型]" in result.output and "[运行结束]" in result.output


def test_run_command_reports_missing_key(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    result = runner.invoke(cli.app, ["run", "修复测试"])
    assert result.exit_code == 2
    assert "缺少 AGENT_API_KEY" in result.output


@pytest.mark.parametrize("budget", ["not-an-integer", "8000"])
def test_run_command_reports_invalid_context_config(monkeypatch, tmp_path, budget):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", budget)
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    result = runner.invoke(cli.app, ["run", "检查文件"])
    assert result.exit_code == 2
    assert result.output.strip()
    assert "Traceback" not in result.output
