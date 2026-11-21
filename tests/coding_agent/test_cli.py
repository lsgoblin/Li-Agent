"""验证迁移后的 run 子命令、参数传递和退出码。"""

import pytest
from typer.testing import CliRunner

from agent_core.state import AgentState
from coding_agent.cli import main as cli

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
    result = runner.invoke(cli.app, ["run", "修复测试", "--workspace", "repo", *stream_option])
    assert result.exit_code == exit_code
    assert "stop_reason=test steps=2" in result.output
    assert "tokens in=10 out=5" in result.output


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
