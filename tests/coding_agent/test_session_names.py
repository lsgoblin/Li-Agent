import os

import pytest
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.main import app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def completed(store, workspace, task="原任务"):
    sid = store.new_session(task, workspace=workspace)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "完成"})
    state.step = 1
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    return sid


def test_name_preserves_history_and_filters_workspaces(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    first = completed(store, tmp_path)
    second = completed(store, tmp_path / "other")
    original = store.load(first)
    store.set_name(first, "修复 中文 测试")
    assert store.load(first) == original
    assert store.describe(first)["name"] == "修复 中文 测试"
    assert [entry["session_id"] for entry in store.summaries(tmp_path)] == [first]
    assert store.describe(second)["name"] == "原任务"
    with store.claim(first):
        with pytest.raises(RuntimeError, match="另一个进程"):
            store.set_name(first, "不能覆盖")


def test_name_keeps_pending_and_repairs_only_incomplete_tail(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "call-1", "type": "function", "function": {"name": "write", "arguments": "{}"}},
    ]})
    store.begin_tools(sid, state)
    pending = store.pending(sid)
    with (tmp_path / f"{sid}.jsonl").open("ab") as file:
        file.write(b'{"name": "incomplete')
    store.set_name(sid, "待人工核对")
    assert store.pending(sid) == pending
    assert store.describe(sid)["stop_reason"] == "interrupted_tools"
    with pytest.raises(UncertainSessionError):
        store.load(sid)


@pytest.mark.parametrize("name", ["", " ", "line\nbreak", "x" * 81])
def test_invalid_name_does_not_write(tmp_path, name):
    store = SessionStore(tmp_path)
    sid = completed(store, tmp_path)
    before = (tmp_path / f"{sid}.jsonl").read_bytes()
    with pytest.raises(ValueError):
        store.set_name(sid, name)
    assert (tmp_path / f"{sid}.jsonl").read_bytes() == before


def test_name_and_filtered_listing_are_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    store = SessionStore(tmp_path / "sessions")
    sid = completed(store, tmp_path)
    other = completed(store, tmp_path / "other")
    runner = CliRunner()
    named = runner.invoke(app, ["name", sid, "中文 会话", "--sessions-dir", str(store.root)])
    assert named.exit_code == 0 and "中文 会话" in named.output
    listing = runner.invoke(app, [
        "sessions", "--sessions-dir", str(store.root), "--workspace", str(tmp_path),
    ])
    assert listing.exit_code == 0 and sid in listing.output and other not in listing.output


async def test_chat_selects_recent_and_can_name_and_switch(tmp_path, monkeypatch, capsys):
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(tmp_path / "sessions"), workspace=str(tmp_path))
    store = SessionStore(config.session_dir)
    sid = completed(store, tmp_path)
    other = completed(store, tmp_path / "other")
    os.utime(store.root / f"{sid}.jsonl", ns=(100, 100))
    os.utime(store.root / f"{other}.jsonl", ns=(200, 200))
    before = store.load(sid)
    messages = iter(["/name 修复 中文", "/sessions", "/new", "/open last", "/session", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    await chat_cli.chat(config, continue_recent=True)
    output = capsys.readouterr().out
    assert store.describe(sid)["name"] == "修复 中文"
    assert output.count(f"已打开会话 {sid}") == 2
    assert other not in output
    assert store.load(sid) == before


async def test_recent_incomplete_session_requires_resume(tmp_path):
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(tmp_path / "sessions"), workspace=str(tmp_path))
    store = SessionStore(config.session_dir)
    store.new_session("未完成", workspace=tmp_path)
    with pytest.raises(ValueError, match="resume"):
        await chat_cli.chat(config, continue_recent=True)
