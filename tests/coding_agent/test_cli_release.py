"""发布入口只做本地验证。"""

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coding_agent.host.version import __version__
from coding_agent.host import main as cli
from coding_agent.host import setup


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith(("AGENT_", "LI_AGENT_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


def invoke(*args, **kwargs):
    return CliRunner().invoke(cli.app, list(args), **kwargs)


def test_offline_entry():
    Path(".env").write_bytes(b"\xff")
    assert invoke("--version").output.strip() == f"li-agent {__version__}"
    help_text = invoke("--help").output
    assert all(word in help_text for word in ("任务与对话", "li-agent run", "doctor", "config"))
    result = invoke(input="不要执行")
    assert result.exit_code == 2 and result.stdout == "" and "run --stdin" in result.stderr
    result = invoke("update")
    assert result.exit_code == 1 and "无法判断" in result.stderr


@pytest.mark.parametrize("stdin,stdout", [(True, False), (False, True), (True, True)])
def test_chat_dispatch(monkeypatch, stdin, stdout):
    from types import SimpleNamespace
    monkeypatch.setattr(cli, "sys", SimpleNamespace(
        stdin=SimpleNamespace(isatty=lambda: stdin), stdout=SimpleNamespace(isatty=lambda: stdout)))
    configured(monkeypatch)
    calls = []

    async def chat(config, **kwargs):
        calls.append((config.model, kwargs["temporary"], kwargs["session_id"]))

    monkeypatch.setattr(cli, "chat", chat)
    result = invoke()
    if stdin and stdout:
        assert result.exit_code == 0 and calls == [("example", False, None)], result.output
    else:
        assert result.exit_code == 2 and not calls


def configured(monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "opaque-synthetic-key")
    monkeypatch.setenv("AGENT_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("AGENT_MODEL", "example")


def test_doctor_and_config(monkeypatch):
    assert invoke("doctor").exit_code == 2
    configured(monkeypatch)
    assert invoke("doctor").exit_code == 0
    assert invoke("doctor", "-w", "missing").exit_code == 2
    assert not Path(".agent-sessions").exists()
    Path(".env").write_text("AGENT_MODEL=file\nAGENT_MODEL_MAX_RETRIES=4\n")
    result = invoke("config", "show")
    assert "model=example" in result.output and "model_max_retries=4" in result.output
    monkeypatch.setenv("AGENT_MODEL", "opaque-synthetic-key")
    assert "opaque" not in invoke("config", "show").output
    monkeypatch.setenv("AGENT_BASE_URL", "https://opaque-synthetic-key@example.invalid")
    result = invoke("doctor")
    assert result.exit_code == 2 and "opaque" not in result.output


def test_init(monkeypatch):
    path = Path(".env")
    assert invoke("init").exit_code == 2
    monkeypatch.setattr(setup, "_interactive", lambda: None)
    answers = "https://example.invalid\nexample\n"
    assert invoke("init", input=answers + "n\n").exit_code != 0 and not path.exists()
    assert invoke("init", input=answers + "y\n").exit_code == 0
    assert invoke("init").exit_code == 2
    assert path.read_text() == "AGENT_BASE_URL=https://example.invalid\nAGENT_MODEL=example\n"


def test_model_preserves_other_settings(monkeypatch):
    monkeypatch.setattr(setup, "_interactive", lambda: None)
    path = Path.home() / ".coding-agent/settings.json"
    path.parent.mkdir()
    path.write_text('{"runtime":{"modelMaxRetries":3}}')
    original = json.loads(path.read_text())
    for value in ("example", "--unset"):
        assert invoke("config", "model", value, input="y\n").exit_code == 0
        assert json.loads(path.read_text()) == (original if value == "--unset" else dict(original, model=value))
    path.write_text("{")
    assert invoke("config", "model", "example", input="y\n").exit_code == 2
    assert path.read_text() == "{"


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "pwsh"])
def test_completion(shell):
    args = ("--shell", shell)
    result = invoke(*args, "--show-completion")
    assert "_LI_AGENT_COMPLETE" in result.output
    assert not list(Path.home().iterdir())
    assert invoke(*args, "--install-completion").exit_code == 0
    assert invoke(*args, "--install-completion").exit_code == 2
    assert {p.name for p in Path.home().iterdir()} == {".coding-agent"}


@pytest.mark.parametrize("args,answers", [
    (["init"], "https://example.invalid\n   \ny\n"),
    (["config", "model", ""], "y\n"),
    (["config", "model", "   "], "y\n"),
])
def test_empty_model_never_writes(monkeypatch, args, answers):
    monkeypatch.setattr(setup, "_interactive", lambda: None)
    assert invoke(*args, input=answers).exit_code == 2
    assert not Path(".env").exists()
    assert not (Path.home() / ".coding-agent").exists()
