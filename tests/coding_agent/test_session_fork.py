from dataclasses import replace

import pytest
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.main import app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def completed(store, workspace):
    sid = store.new_session("原始任务", workspace=workspace)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "第一轮"})
    state.step = 1
    state.tokens_in = 10
    state.tokens_out = 2
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    state = state.next_turn("第二轮任务")
    store.append_step(sid, state)
    state.messages.append({"role": "assistant", "content": "第二轮完成"})
    state.step = 2
    state.tokens_in = 20
    state.tokens_out = 4
    state.finished = True
    state.stop_reason = "done"
    state.summary = "第一轮摘要"
    state.summary_until = 2
    store.append_step(sid, state)
    store.set_name(sid, "原会话")
    return sid


def test_fork_preserves_history_and_can_extend_independently(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    original = store.load(source)
    source_path = store.root / f"{source}.jsonl"
    with source_path.open("ab") as file:
        file.write(b'{"state":')
    before = source_path.read_bytes()
    child = store.fork(source)
    assert store.load(child) == replace(original, session_id=child)
    assert store.describe(child)["parent_session_id"] == source
    assert store.describe(child)["name"] == "原会话"
    assert store.workspace(child) == str(tmp_path)

    state = store.load(child).next_turn("另一种方向")
    with store.claim(child):
        store.append_step(child, state)
        state.messages.append({"role": "assistant", "content": "分支完成"})
        state.step += 1
        state.finished = True
        state.stop_reason = "done"
        store.append_step(child, state)
    assert store.load(child).messages[-2]["content"] == "另一种方向"
    assert source_path.read_bytes() == before
    assert store.load(source) == original


@pytest.mark.parametrize("reason", ["", "requires_approval", "no_progress", "cancelled"])
def test_fork_refuses_unfinished_states(tmp_path, reason):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    with pytest.raises(ValueError, match="resume"):
        store.fork(sid)
    assert store.list_sessions() == [sid]


def test_fork_refuses_pending_and_locked_sessions(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    with store.claim(sid):
        with pytest.raises(RuntimeError, match="另一个进程"):
            store.fork(sid)
    state = store.load(sid).next_turn("待执行")
    store.append_step(sid, state)
    state.step += 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "call-1", "type": "function", "function": {"name": "write", "arguments": "{}"}},
    ]})
    store.begin_tools(sid, state)
    with pytest.raises(UncertainSessionError):
        store.fork(sid)
    with pytest.raises(UncertainSessionError):
        store.fork(sid, turn=1)
    assert store.pending(sid) is not None
    assert store.list_sessions() == [sid]


def test_failed_fork_publication_cleans_temporary_file(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()

    def fail(*args):
        raise OSError("publication failed")

    monkeypatch.setattr("coding_agent.host.session.store.os.link", fail)
    with pytest.raises(OSError, match="publication failed"):
        store.fork(sid)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before
    assert {path.name for path in store.root.iterdir()} == {f"{sid}.jsonl", f"{sid}.lock"}


def test_fork_id_collision_preserves_existing_session(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()

    class ExistingId:
        hex = sid

    monkeypatch.setattr("coding_agent.host.session.store.uuid4", ExistingId)
    with pytest.raises(FileExistsError):
        store.fork(sid)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before
    assert store.list_sessions() == [sid]


async def test_fork_cli_and_chat_are_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    result = CliRunner().invoke(app, ["fork", source, "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    [child] = [sid for sid in store.list_sessions() if sid != source]
    assert child in result.output

    messages = iter(["/fork", "/name 分叉会话", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await chat_cli.chat(config, session_id=child)
    [grandchild] = [sid for sid in store.list_sessions() if sid not in (source, child)]
    assert store.describe(grandchild)["parent_session_id"] == child
    assert store.describe(grandchild)["name"] == "分叉会话"
    assert store.describe(child)["name"] == store.describe(source)["name"] == "原会话"


def test_historical_fork_keeps_only_selected_turns_and_their_summary(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    original = store.load(source)
    before = (store.root / f"{source}.jsonl").read_bytes()
    turns = store.history(source)
    assert [(item["turn"], item["step"]) for item in turns] == [(1, 1), (2, 2)]
    child = store.fork(source, turn=1)
    state = store.load(child)
    assert state.messages == original.messages[:2]
    assert state.step == 1 and state.tokens_in == 10 and state.tokens_out == 2
    assert state.summary == "" and state.summary_until == 0
    assert store.describe(child)["parent_turn"] == 1
    assert store.describe(child)["name"] == "原会话"
    next_state = state.next_turn("从第一轮尝试新方案")
    with store.claim(child):
        store.append_step(child, next_state)
    assert store.load(child).messages[-1]["content"] == "从第一轮尝试新方案"
    assert (store.root / f"{source}.jsonl").read_bytes() == before


@pytest.mark.parametrize("turn", [0, -1, True, 99])
def test_invalid_history_selection_creates_no_branch(tmp_path, turn):
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    with pytest.raises(ValueError):
        store.fork(source, turn=turn)
    assert store.list_sessions() == [source]


async def test_history_cli_and_chat_select_completed_turn(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    runner = CliRunner()
    shown = runner.invoke(app, ["history", source, "--sessions-dir", str(store.root)])
    assert shown.exit_code == 0 and "turn=1" in shown.output and "turn=2" in shown.output
    result = runner.invoke(app, ["fork", source, "--turn", "1", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    [child] = [sid for sid in store.list_sessions() if sid != source]
    assert len(store.load(child).messages) == 2

    messages = iter(["/history", "/fork 1", "/session", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await chat_cli.chat(config, session_id=source)
    [other] = [sid for sid in store.list_sessions() if sid not in (source, child)]
    assert store.describe(other)["parent_turn"] == 1
    assert len(store.load(other).messages) == 2
    assert "turn=2" in capsys.readouterr().out
