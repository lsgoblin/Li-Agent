import json
import pytest
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.main import app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


def session(store, workspace):
    sid = store.new_session('任务 <script>alert(1)</script>', workspace=workspace)
    state = store.load(sid)
    state.messages.append({
        "role": "assistant", "content": "中文 inherited-secret file-secret sk-example123",
        "reasoning_content": "内部推理记录",
    })
    state.step = 1
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    return sid


def test_export_escapes_html_and_redacts_both_credential_sources(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "inherited-secret")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    (tmp_path / ".env").write_text("AGENT_API_KEY=file-secret\n", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    runner = CliRunner()
    for suffix in ("html", "jsonl"):
        output = tmp_path / f"导出.{suffix}"
        result = runner.invoke(app, ["export", sid, str(output), "--sessions-dir", str(store.root)])
        assert result.exit_code == 0, result.output
        content = output.read_text(encoding="utf-8")
        assert "inherited-secret" not in content and "file-secret" not in content
        assert "sk-example123" not in content and "[REDACTED]" in content
        if suffix == "html":
            assert "<script>" not in content and "&lt;script&gt;" in content
            assert "内部推理记录" not in content
        else:
            records = [json.loads(line) for line in content.splitlines()]
            assert records[0]["session_id"] == sid
            assert records[-1]["state"]["messages"][-1]["reasoning_content"] == "内部推理记录"
    assert (store.root / f"{sid}.jsonl").read_bytes() == before


def test_export_keeps_pending_status_and_rejects_existing_output(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("待执行", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "call-1", "type": "function", "function": {"name": "write", "arguments": "{}"}},
    ]})
    store.begin_tools(sid, state)
    before = store.pending(sid)
    output = tmp_path / "pending.html"
    store.export(sid, output)
    assert "未决工具" in output.read_text(encoding="utf-8")
    assert "interrupted_tools" in output.read_text(encoding="utf-8")
    assert store.pending(sid) == before
    original_export = output.read_bytes()
    with pytest.raises(FileExistsError):
        store.export(sid, output)
    assert output.read_bytes() == original_export
    assert sorted(path.name for path in tmp_path.iterdir()) == ["pending.html", "sessions"]
    with pytest.raises(ValueError, match="存储目录"):
        store.export(sid, store.root / "archive.jsonl")


async def test_chat_export_supports_spaces_and_needs_no_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    store = SessionStore(tmp_path / "sessions")
    sid = session(store, tmp_path)
    messages = iter(["/export 中文 会话.html", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="file-secret", session_dir=str(store.root), workspace=str(tmp_path))
    await chat_cli.chat(config, session_id=sid)
    output = tmp_path / "中文 会话.html"
    assert output.is_file()
    assert "file-secret" not in output.read_text(encoding="utf-8")
