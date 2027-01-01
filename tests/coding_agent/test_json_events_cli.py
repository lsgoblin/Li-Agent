"""非交互 JSONL 模式与实际运行、保存及恢复的接口。"""

import json
import os
import subprocess
import sys
from pathlib import Path
from queue import Queue
from threading import Thread

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as runtime
from coding_agent.cli.main import app
from coding_agent.host.session.store import SessionStore


runner = CliRunner()
key = "synthetic-only-credential"


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    monkeypatch.setenv("AGENT_API_KEY", key)
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return tmp_path


def records(stdout):
    events = [json.loads(line) for line in stdout.splitlines()]
    assert events
    assert all(set(event) == {"kind", "version", "run_id", "sequence", "session_id", "step", "data"} for event in events)
    assert {event["version"] for event in events} == {1}
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert len({event["run_id"] for event in events}) == 1
    assert len({event["session_id"] for event in events}) == 1
    assert (events[0]["kind"], events[-1]["kind"]) == ("run_start", "run_end")
    return events


def test_run_json_events_and_completed_resume(workspace, monkeypatch):
    (workspace / "note.txt").write_text("中文工具正文", encoding="utf-8")
    calls = []

    async def stream(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            yield StreamEvent("tool_call", tool_call_id="read-1", tool_name="read",
                              tool_args_raw='{"path":"note.txt"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="第一行\n")
            yield StreamEvent("text_delta", text=f"第二行 {key} sk-synthetic-secret")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    result = runner.invoke(app, ["run", "--json", "--verbose-tools", "--no-stream", "task"])
    assert result.exit_code == 0, result.exception
    assert not result.stderr
    assert key not in result.stdout and "sk-synthetic-secret" not in result.stdout
    events = records(result.stdout)
    tool_events = [event for event in events if event["kind"] in {"tool_start", "tool_end"}]
    assert [event["kind"] for event in tool_events] == ["tool_start", "tool_end"]
    assert [(event["step"], event["data"]["tool_call_id"]) for event in tool_events] == [(1, "read-1")] * 2
    tool = tool_events[-1]["data"]["result"]
    assert tool["ok"] is True and "中文工具正文" in tool["content"]
    deltas = [event["data"]["text"] for event in events if event["kind"] == "text_delta"]
    assert "".join(deltas) == "第一行\n第二行 [REDACTED] [REDACTED]"
    assert events[-1]["data"]["finished"] and events[-1]["data"]["persisted"]
    sid = events[0]["session_id"]

    result = runner.invoke(app, ["resume", sid, "--json"])
    assert result.exit_code == 0 and not result.stderr
    resumed = records(result.stdout)
    assert [event["kind"] for event in resumed] == ["run_start", "run_end"]
    assert resumed[0]["run_id"] != events[0]["run_id"]
    assert resumed[-1]["session_id"] == sid and resumed[-1]["step"] == 2
    assert not resumed[-1]["data"]["persisted"]
    assert len(calls) == 2


@pytest.mark.parametrize("args", [["run", "--json", ""], ["resume", "--json", "0" * 32]])
def test_json_preflight_errors_only_use_stderr(workspace, args):
    result = runner.invoke(app, args)
    assert result.exit_code == 2 and result.stderr
    assert not result.stdout


def test_json_budget_stop_is_a_structured_unfinished_run(workspace, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "8001")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **kw: pytest.fail("请求超预算不应调用模型"))
    result = runner.invoke(app, ["run", "--json", "task"])
    assert result.exit_code == 1, result.output
    ending = records(result.stdout)[-1]
    assert ending["data"]["stop_reason"] == "context_overflow"
    assert ending["data"]["finished"] is False and ending["step"] == 0


def test_json_output_failure_is_reported_after_state_is_saved(workspace):
    # 等父进程读到首帧并关闭管道，再让合成响应完成。
    script = """
import sys
from agent_ai.types import StreamEvent
from coding_agent.host import runtime as runtime
from coding_agent.cli.main import main

async def stream(*args, **kwargs):
    assert sys.stdin.read(1) == "x"
    yield StreamEvent("text_delta", text="saved answer")
    yield StreamEvent("done", finish_reason="stop")

runtime.requests.stream_chat = stream
main()
"""
    env = {**os.environ, "PYTHONPATH": str(Path(runtime.__file__).resolve().parents[1]),
           "USERPROFILE": str(workspace / "empty-home"), "HOME": str(workspace / "empty-home"),
           "PYTHONIOENCODING": "utf-8"}
    with subprocess.Popen([sys.executable, "-c", script, "run", "--json", "task"], env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          encoding="utf-8") as process:
        lines = Queue()
        reader = Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            first = json.loads(lines.get(timeout=20))
            assert first["kind"] == "run_start"
            process.stdout.close()
            process.stdin.write("x")
            process.stdin.close()
            exit_code = process.wait(timeout=25)
            stderr = process.stderr.read()
        finally:
            if process.poll() is None:
                process.kill()
            reader.join(timeout=5)

    assert "JSON 事件输出失败" in stderr
    state = SessionStore(workspace / "sessions").load(first["session_id"])
    assert state.finished and state.messages[-1]["content"] == "saved answer"
    assert exit_code == 2
