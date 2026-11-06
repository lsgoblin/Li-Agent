from dataclasses import replace

import pytest
from typer.testing import CliRunner

from coding_agent.cli import chat as chat_cli
from coding_agent.cli.main import app
from coding_agent.config import Config
from coding_agent.core.session import SessionStore, UncertainSessionError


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
    assert store.pending(sid) is not None
    assert store.list_sessions() == [sid]


def test_failed_fork_publication_cleans_temporary_file(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()

    def fail(*args):
        raise OSError("publication failed")

    monkeypatch.setattr("coding_agent.core.session.os.link", fail)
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

    monkeypatch.setattr("coding_agent.core.session.uuid4", ExistingId)
    with pytest.raises(FileExistsError):
        store.fork(sid)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before
    assert store.list_sessions() == [sid]


async def test_fork_cli_and_chat_are_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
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
    config = Config(api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await chat_cli.chat(config, session_id=child)
    [grandchild] = [sid for sid in store.list_sessions() if sid not in (source, child)]
    assert store.describe(grandchild)["parent_session_id"] == child
    assert store.describe(grandchild)["name"] == "分叉会话"
    assert store.describe(child)["name"] == store.describe(source)["name"] == "原会话"
