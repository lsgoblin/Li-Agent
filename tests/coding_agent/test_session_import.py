import json
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.main import app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore, UncertainSessionError


def archive(tmp_path):
    store = SessionStore(tmp_path / "source")
    sid = store.new_session("历史任务", workspace=tmp_path)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "已完成"})
    state.step = 1
    state.finished = True
    state.stop_reason = "done"
    state.tokens_in = 20
    store.append_step(sid, state)
    store.set_name(sid, "中文记录")
    path = store.export(sid, tmp_path / "会话 归档.jsonl")
    return store, sid, path


def test_import_roundtrip_preserves_state_and_can_append_new_turn(tmp_path):
    source, sid, path = archive(tmp_path)
    destination = SessionStore(tmp_path / "destination")
    original = source.load(sid)
    before = path.read_bytes()
    new_id = destination.import_session(path)
    assert new_id != sid
    assert destination.load(new_id) == replace(original, session_id=new_id)
    assert destination.describe(new_id)["name"] == "中文记录"
    assert destination.describe(new_id)["imported_from_session_id"] == sid
    assert destination.workspace(new_id) == str(tmp_path)
    state = destination.load(new_id).next_turn("新要求")
    with destination.claim(new_id):
        destination.append_step(new_id, state)
    assert destination.load(new_id).messages[-1]["content"] == "新要求"
    assert source.load(sid) == original and path.read_bytes() == before


def test_import_keeps_pending_and_requires_explicit_workspace_override(tmp_path):
    source, sid, _ = archive(tmp_path)
    state = source.load(sid).next_turn("操作")
    source.append_step(sid, state)
    state.step += 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "call-1", "type": "function", "function": {"name": "write", "arguments": "{}"}},
    ]})
    source.begin_tools(sid, state)
    path = source.export(sid, tmp_path / "pending.jsonl")
    workspace = tmp_path / "new-workspace"
    workspace.mkdir()
    destination = SessionStore(tmp_path / "destination")
    new_id = destination.import_session(path, workspace=workspace)
    assert destination.workspace(new_id) == str(workspace)
    assert destination.pending(new_id) == source.pending(sid)
    with pytest.raises(UncertainSessionError):
        destination.load(new_id)


@pytest.mark.parametrize("damage", ["tail", "id", "state", "version"])
def test_invalid_import_publishes_nothing(tmp_path, damage):
    _, _, path = archive(tmp_path)
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if damage == "id":
        records[0]["session_id"] = "../outside"
    elif damage == "state":
        records[1]["state"]["tokens_in"] = -1
    elif damage == "version":
        records[0]["version"] = 99
    content = "".join(json.dumps(record) + "\n" for record in records)
    if damage == "tail":
        content += '{"state":'
    path.write_text(content, encoding="utf-8")
    destination = SessionStore(tmp_path / "destination")
    with pytest.raises(ValueError):
        destination.import_session(path)
    assert destination.list_sessions() == []


async def test_import_cli_and_chat_are_offline_and_redact_credentials(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "inherited-secret")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    _, _, path = archive(tmp_path)
    content = path.read_text(encoding="utf-8").replace("已完成", "已完成 inherited-secret sk-example123")
    path.write_text(content, encoding="utf-8")
    destination = SessionStore(tmp_path / "destination")
    result = CliRunner().invoke(app, ["import", str(path), "--sessions-dir", str(destination.root)])
    assert result.exit_code == 0, result.output
    [sid] = destination.list_sessions()
    assert "[REDACTED]" in destination.load(sid).messages[-1]["content"]
    messages = iter([f"/import {path}", "/session", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", session_dir=str(destination.root), workspace=str(tmp_path))
    await chat_cli.chat(config)
    assert len(destination.list_sessions()) == 2
    assert "尚未提交任务" in capsys.readouterr().out
