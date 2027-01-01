"""保存的摘要、完成状态、工作区和续跑边界。"""

from dataclasses import asdict
import asyncio
import json
import shlex
import threading

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent, Usage
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as app
from coding_agent.host.runtime import resume_task, run_task
from coding_agent.cli.main import app as cli
from coding_agent.host.config import Config
from coding_agent.core.context import estimate_prompt_tokens, group_messages
from coding_agent.host.session.store import SessionStore


@pytest.fixture
def recovery_session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "home")
    for key, value in {
        "AGENT_API_KEY": "test-key", "AGENT_MODEL": "test-model", "AGENT_BASE_URL": "http://127.0.0.1:1",
        "AGENT_CONTEXT_TOKEN_BUDGET": "44000", "AGENT_MAX_OUTPUT_TOKENS": "4000",
        "AGENT_CONTEXT_SAFETY_MARGIN": "4000", "AGENT_WORKSPACE": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "default sessions"))
    store = SessionStore(tmp_path / "custom sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    state.messages.extend([
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "write-1", "type": "function", "function": {"name": "write", "arguments": "{}"}},
            {"id": "read-1", "type": "function", "function": {"name": "read", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "write-1", "content": "write succeeded"},
        {"role": "tool", "tool_call_id": "read-1", "content": "x" * 10_000},
    ])
    state.step, state.tokens_in, state.tokens_out = 1, 100, 20
    state.stop_reason = "context_overflow"
    # 直接写入尚未保存本轮起点的旧版完整快照。
    legacy = asdict(state)
    del legacy["turn_start_step"]
    del legacy["context_error"]
    log = store.root / f"{sid}.jsonl"
    with log.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"state": legacy}, ensure_ascii=False) + "\n")
    return store, state


@pytest.mark.parametrize("relative", [True, False])
def test_cli_context_recovery_preserves_pairs_and_usage(recovery_session, monkeypatch, relative):
    store, saved = recovery_session
    monkeypatch.setattr(ToolRegistry, "get", lambda *args: pytest.fail("saved tool was replayed"))
    requests = []

    async def stream(messages, schemas, **kwargs):
        with pytest.raises(RuntimeError), SessionStore(store.root).claim(saved.session_id):
            pytest.fail("session lock was released before the request")
        requests.append(messages)
        assert estimate_prompt_tokens(messages, tools=schemas) <= 8000
        yield StreamEvent("text_delta", text="finished")
        yield StreamEvent("usage", usage=Usage(30, 5))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    runner = CliRunner()
    args = [saved.session_id, "--sessions-dir", str(store.root)]
    directory = store.root.name if relative else str(store.root)
    diagnosis = runner.invoke(cli, ["diagnose", saved.session_id, "--sessions-dir", directory])
    assert diagnosis.exit_code == 0, diagnosis.output
    hint = next(line for line in diagnosis.output.splitlines() if line.startswith("li-agent resume"))
    assert shlex.split(hint) == [
        "li-agent", "resume", saved.session_id, "--recover-context", "--sessions-dir", store.root.as_posix(),
    ]
    assert "可尝试 resume" not in diagnosis.output
    command = shlex.split(hint)[1:] if relative else ["resume", *args]
    result = runner.invoke(cli, [*command, "--no-skills", "--no-stream"])
    assert result.exit_code == 0, result.output
    assert len(requests) == 1
    group = group_messages(requests[0])[-1]
    assert group[:2] == saved.messages[1:3]
    assert group[2]["tool_call_id"] == "read-1" and "省略正文" in group[2]["content"]
    with store.claim(saved.session_id):
        final = store.load(saved.session_id)
    assert final.finished and final.step == 2
    assert (final.tokens_in, final.tokens_out) == (130, 25)
    assert final.messages[:-1] == saved.messages
    log = store.root / f"{saved.session_id}.jsonl"
    appended = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()[2:]]
    assert any("base" in row and row["state"]["messages"] == final.messages[-1:] for row in appended)


def test_diagnose_omits_recovery_hint_for_oversize_arguments(recovery_session, tmp_path, monkeypatch):
    store, _ = recovery_session
    requests = []

    async def stream(messages, schemas, **kwargs):
        requests.append(messages)
        yield StreamEvent(
            "tool_call", tool_call_id="write-1", tool_name="write",
            tool_args_raw=json.dumps({"path": "synthetic.txt", "content": "x" * 10_000}),
        )
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    runner = CliRunner()
    with monkeypatch.context() as run_env:
        run_env.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "16000")
        result = runner.invoke(cli, ["run", "task", "--sessions-dir", str(store.root), "--no-skills", "--no-stream"])
    assert result.exit_code == 1 and "context_overflow" in result.output
    sid = next(line.split("=")[1] for line in result.output.splitlines() if line.startswith("session_id="))
    saved = store.load(sid)
    diagnosis = runner.invoke(cli, ["diagnose", sid, "--sessions-dir", str(store.root)])
    assert diagnosis.exit_code == 0, diagnosis.output
    assert "调用参数" in diagnosis.output
    assert "--recover-context" not in diagnosis.output
    assert "当前没有可缩减的工具结果正文" in diagnosis.output
    assert "AGENT_CONTEXT_TOKEN_BUDGET" in diagnosis.output
    attempt = runner.invoke(cli, [
        "resume", sid, "--sessions-dir", str(store.root), "--recover-context", "--no-skills", "--no-stream",
    ])
    assert attempt.exit_code == 1 and "仍超出输入预算" in attempt.output
    assert (tmp_path / "synthetic.txt").stat().st_size == 10_000
    assert len(requests) == 1 and store.load(sid) == saved


def test_cli_context_recovery_can_still_overflow(recovery_session, monkeypatch):
    store, saved = recovery_session
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "36001")
    monkeypatch.setattr(app.requests, "stream_chat", lambda *args, **kwargs: pytest.fail("over-budget request"))
    result = CliRunner().invoke(cli, [
        "resume", saved.session_id, "--sessions-dir", str(store.root),
        "--no-skills", "--no-stream", "--recover-context",
    ])
    assert result.exit_code == 1 and "仍超出输入预算" in result.output
    with store.claim(saved.session_id):
        updated = store.load(saved.session_id)
        assert "固定输入" in updated.context_error
        assert asdict(updated) == {**asdict(saved), "context_error": updated.context_error}


@pytest.mark.parametrize("reason", ["requires_approval", "no_progress", "interrupted_tools"])
async def test_context_recovery_preserves_resume_guards(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    state = store.load(sid)
    if reason == "interrupted_tools":
        state.step = 1
        state.messages.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": "w", "type": "function", "function": {"name": "write", "arguments": "{}"}},
        ]})
        store.begin_tools(sid, state)
    else:
        state.stop_reason = reason
        store.append_step(sid, state)
    snapshot = (store.root / f"{sid}.jsonl").read_bytes()
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused")
    with pytest.raises((ValueError, RuntimeError), match=reason if reason != "interrupted_tools" else "禁止自动重放"):
        await resume_task(sid, config, store=store, recover_context=True)
    assert (store.root / f"{sid}.jsonl").read_bytes() == snapshot


async def test_initial_overflow_is_persisted_with_workspace(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), context_token_budget=8001)
    state = await run_task("task", config, store=store)
    assert state.step == 0 and state.stop_reason == "context_overflow"
    assert asdict(store.load(state.session_id)) == asdict(state)
    assert store.workspace(state.session_id) == str(tmp_path.resolve())


async def test_completed_resume_preserves_summary_cost_and_jsonl(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("task", workspace=tmp_path)
    saved = AgentState(messages=[{"role": "user", "content": "task"},
                                 {"role": "assistant", "content": "old"},
                                 {"role": "assistant", "content": "finished"}],
                       summary="old fact", summary_until=2, tokens_in=100, tokens_out=20,
                       step=2, finished=True, stop_reason="done", session_id=sid)
    store.append_step(sid, saved)
    path = store.root / f"{sid}.jsonl"
    original = path.read_bytes()
    state = await resume_task(sid, Config(model="test-model", api_key="unused", base_url="http://127.0.0.1:1"), store=store)
    assert state == saved
    assert path.read_bytes() == original


async def test_legacy_unbound_session_cannot_resume_implicitly(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("task")
    with pytest.raises(ValueError, match="工作区绑定"):
        await resume_task(sid, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)


async def test_cancel_waits_for_an_inflight_disk_write_before_releasing_lock(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class SlowStore(SessionStore):
        def append_step(self, session_id, state):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test disk gate")
            super().append_step(session_id, state)

    store = SlowStore(tmp_path / "sessions")
    running = asyncio.create_task(run_task(
        "task", Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), context_token_budget=8001), store=store,
    ))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        sid = store.list_sessions()[0]
        running.cancel()
        await asyncio.sleep(0)
        running.cancel()
        done, _ = await asyncio.wait([running], timeout=.05)
        assert not done
        with pytest.raises(RuntimeError):
            with store.claim(sid):
                pass
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await running
        with store.claim(sid):
            assert store.load(sid).stop_reason == "context_overflow"
    finally:
        release.set()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
