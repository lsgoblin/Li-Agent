"""离线检查凭据配置，使用合成值与回环服务。"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from agent_core.events import RunEvent
from coding_agent.cli.json_events import event_record
from coding_agent.cli.main import app
from coding_agent.config import Config, StartupEnv
from coding_agent.core.session import SessionStore
from test_retry_loopback import LoopbackModel, text_response
from test_rpc import make_server


runner = CliRunner()
PROCESS_KEY = "synthetic-opaque-process-value"
FILE_KEY = "synthetic-opaque-file-value"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    monkeypatch.setenv("AGENT_API_KEY", "")
    monkeypatch.delenv("AGENT_API_KEY")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "synthetic-model")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1")
    return tmp_path


@pytest.mark.parametrize(("process", "file", "source", "status"), [
    (None, None, "none", "missing"),
    (None, "", "dotenv", "blank"),
    (None, FILE_KEY, "dotenv", "configured"),
    (PROCESS_KEY, None, "process_env", "configured"),
    (PROCESS_KEY, FILE_KEY, "process_env", "configured"),
    ("", FILE_KEY, "process_env", "blank"),
    ("  ", FILE_KEY, "process_env", "blank"),
])
def test_credentials_inspects_same_effective_value_without_loading(isolated, monkeypatch, process, file, source, status):
    if process is not None:
        monkeypatch.setenv("AGENT_API_KEY", process)
    if file is not None:
        (isolated / ".env").write_text(f"AGENT_API_KEY={file}\nAGENT_API_KEY=unused-later\n", encoding="utf-8")
    result = runner.invoke(app, ["credentials"])
    assert result.exit_code == 0 and not result.stderr
    assert f"source={source} local_status={status} endpoint_status=unknown" in result.stdout
    assert "同端点" in result.stdout
    assert PROCESS_KEY not in result.stdout and FILE_KEY not in result.stdout
    assert os.environ.get("AGENT_API_KEY") == process
    startup = StartupEnv()
    if status == "configured":
        assert Config.from_env(env=startup).api_key == (process or file)
        assert startup.api_key_status() == (source, status)
    else:
        with pytest.raises(RuntimeError, match="AGENT_API_KEY"):
            Config.from_env(env=startup)


def test_credentials_subprocess_needs_no_connection_or_user_settings(isolated):
    home = isolated / "empty-home"
    (home / ".coding-agent").mkdir(parents=True)
    (home / ".coding-agent/settings.json").write_text("not json", encoding="utf-8")
    (isolated / ".env").write_text(f'AGENT_API_KEY="{FILE_KEY}"\n', encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AGENT_")}
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"),
               PYTHONUTF8="1", USERPROFILE=str(home), HOME=str(home))
    result = subprocess.run([sys.executable, "-m", "coding_agent", "credentials"],
                            cwd=isolated, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=15)
    assert result.returncode == 0 and not result.stderr
    assert "source=dotenv local_status=configured endpoint_status=unknown" in result.stdout
    assert FILE_KEY not in result.stdout


def test_malformed_dotenv_has_unknown_state_and_keeps_process_redaction(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", f"  {PROCESS_KEY}  ")
    (isolated / ".env").write_bytes(b"\xff")
    info = runner.invoke(app, ["credentials"])
    assert info.exit_code == 2 and "凭据状态未知" in info.stderr and not info.stdout

    result = runner.invoke(app, ["run", "--json", "--file", str(isolated / PROCESS_KEY)])
    assert result.exit_code == 2 and "[REDACTED]" in result.stderr and not result.stdout
    assert PROCESS_KEY not in result.stderr


def test_normalized_credentials_redacted_in_preflight_and_export(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", f"  {PROCESS_KEY}  ")
    file_name = "agent_api_key" if os.name == "nt" else "AGENT_API_KEY"
    (isolated / ".env").write_text(f'{file_name}=" {FILE_KEY} "\n', encoding="utf-8")
    result = runner.invoke(app, ["run", "--json", "--file", str(isolated / (PROCESS_KEY + FILE_KEY))])
    assert result.exit_code == 2 and result.stderr.count("[REDACTED]") == 2
    assert not result.stdout and PROCESS_KEY not in result.stderr and FILE_KEY not in result.stderr

    store = SessionStore(isolated / "sessions")
    sid = store.new_session(f"synthetic user input {PROCESS_KEY} {FILE_KEY}", workspace=isolated)
    output = isolated / "safe.jsonl"
    result = runner.invoke(app, ["export", sid, str(output)])
    assert result.exit_code == 0
    assert PROCESS_KEY not in output.read_text(encoding="utf-8") and FILE_KEY not in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("status", [401, 403])
def test_provider_auth_error_body_not_logged_or_displayed(isolated, monkeypatch, status):
    monkeypatch.setenv("AGENT_API_KEY", PROCESS_KEY)
    (isolated / ".env").write_text(f"AGENT_API_KEY={FILE_KEY}\n", encoding="utf-8")
    with LoopbackModel([{"status": status, "message": f"echo {PROCESS_KEY} {FILE_KEY}"}]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = runner.invoke(app, ["run", "--json", "synthetic task"])
        text = runner.invoke(app, ["run", "--temporary", "synthetic task"])
    assert len(server.requests) == 2
    assert result.exit_code == text.exit_code == 1
    events = [json.loads(line) for line in result.stdout.splitlines()]
    errors = [event["data"] for event in events if event["kind"] == "error"]
    assert [data["http_status"] for data in errors if "http_status" in data] == [status]
    assert f"HTTP {status}" in text.output
    if status == 401:
        assert "当次认证被拒绝" in text.output and "过期" not in text.output
    sid = events[-1]["session_id"]
    log = (isolated / "sessions" / f"{sid}.jsonl").read_text(encoding="utf-8")
    assert f"http_{status}" in log
    for secret in (PROCESS_KEY, FILE_KEY):
        assert all(secret not in value for value in (result.output, text.output, log))


def test_event_record_filters_free_status_but_preserves_fixed_retry_outcome():
    outcome = "重试失败"
    event = RunEvent("retry_end", "run", 1, "session", 1, {"outcome": outcome, "detail": outcome})
    assert event_record(event, (outcome,))["data"] == {"outcome": outcome, "detail": "[REDACTED]"}
    free_reason = f"gateway-{FILE_KEY}-halted"
    event = RunEvent("run_end", "run", 2, "session", 1, {"stop_reason": free_reason})
    assert event_record(event, (FILE_KEY,))["data"]["stop_reason"] == "gateway-[REDACTED]-halted"


def test_shadowed_dotenv_value_preserves_fixed_jsonl_status(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", PROCESS_KEY)
    (isolated / ".env").write_text("AGENT_API_KEY=done\n", encoding="utf-8")
    with LoopbackModel([text_response("literal done")]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = runner.invoke(app, ["run", "--json", "synthetic task"])
    assert result.exit_code == 0
    records = [json.loads(line) for line in result.stdout.splitlines()]
    ending = records[-1]
    state = SessionStore(isolated / "sessions").load(ending["session_id"])
    assert ending["kind"] == "run_end" and ending["data"]["finished"]
    assert ending["data"]["stop_reason"] == state.stop_reason == "done"
    assert [item["data"]["stop_reason"] for item in records if item["kind"] == "turn_end"] == ["done"]
    assert [item["data"]["text"] for item in records if item["kind"] == "text_delta"] == ["literal [REDACTED]"]


async def test_shadowed_dotenv_value_preserves_fixed_rpc_event_status(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", PROCESS_KEY)
    (isolated / ".env").write_text("AGENT_API_KEY=done\n", encoding="utf-8")
    with LoopbackModel([text_response("literal done")]) as api:
        monkeypatch.setenv("AGENT_BASE_URL", api.base_url)
        server, out = make_server(isolated)
        await server._handle_line(b'{"id":27,"type":"submit","message":"synthetic task"}\n')
        state = await server._run.task
    records = [json.loads(line) for line in out.getvalue().splitlines()]
    ending = next(item for item in records if item.get("kind") == "run_end")
    assert ending["data"]["stop_reason"] == state.stop_reason == "done"
    assert ending["data"]["finished"] is True


@pytest.mark.parametrize(("finish_reason", "expected"), [
    (PROCESS_KEY, "model_[REDACTED]"),
    (f"gateway-{FILE_KEY}-halted", "model_gateway-[REDACTED]-halted"),
])
def test_provider_stop_metadata_redacts_key_before_persistence(isolated, monkeypatch, finish_reason, expected):
    monkeypatch.setenv("AGENT_API_KEY", PROCESS_KEY)
    (isolated / ".env").write_text(f"AGENT_API_KEY={FILE_KEY}\n", encoding="utf-8")
    with LoopbackModel([text_response("", finish_reason=finish_reason)]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = runner.invoke(app, ["run", "--json", "synthetic task"])
        terminal = runner.invoke(app, ["run", "--no-stream", "--temporary", "synthetic task"])
    assert result.exit_code == terminal.exit_code == 1
    ending = json.loads(result.stdout.splitlines()[-1])
    assert ending["data"]["stop_reason"] == expected
    assert f"stop_reason={expected}" in terminal.output
    store = SessionStore(isolated / "sessions")
    sid = ending["session_id"]
    assert store.load(sid).stop_reason == expected
    assert store.metrics(sid)[0]["outcome"] == expected.removeprefix("model_")
    log = (store.root / f"{sid}.jsonl").read_text(encoding="utf-8")
    for value in (result.output, terminal.output, log):
        assert PROCESS_KEY not in value and FILE_KEY not in value


def test_finish_code_matching_credential_keeps_runtime_semantics(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "stop")
    with LoopbackModel([text_response("expected answer")]) as server:
        monkeypatch.setenv("AGENT_BASE_URL", server.base_url)
        result = runner.invoke(app, ["run", "--json", "synthetic task"])
    assert result.exit_code == 0
    ending = json.loads(result.stdout.splitlines()[-1])
    assert ending["data"]["stop_reason"] == "done" and ending["data"]["finished"] is True


async def test_rpc_error_masks_known_value_but_keeps_request_id(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", PROCESS_KEY)
    (isolated / ".env").write_text(f"AGENT_API_KEY={FILE_KEY}\n", encoding="utf-8")
    server, out = make_server(isolated)
    await server._handle_line(json.dumps({"id": 17, "type": FILE_KEY}).encode() + b"\n")
    response = json.loads(out.getvalue())
    assert response["id"] == 17 and response["success"] is False
    assert response["command"] == "[REDACTED]" and "[REDACTED]" in response["error"]
    assert FILE_KEY.encode() not in out.getvalue()


async def test_rpc_known_command_matching_credential_keeps_protocol_name(isolated, monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "submit")
    server, out = make_server(isolated)
    await server._handle_line(b'{"id":18,"type":"submit","message":""}\n')
    response = json.loads(out.getvalue())
    assert response["id"] == 18 and response["command"] == "submit"
    assert response["success"] is False
