from rich.console import Console
from typer.testing import CliRunner

from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host.console import render
from coding_agent.host.main import app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


def completed(store, workspace):
    sid = store.new_session("分支任务", workspace=workspace)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "完成"})
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    return sid


def test_tree_shows_nested_forks_and_keeps_import_as_separate_root(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    child = store.fork(source, turn=1)
    grandchild = store.fork(child)
    archive = store.export(child, tmp_path / "archive.jsonl")
    imported = store.import_session(archive)
    imported_child = store.fork(imported)
    assert store.describe(imported_child)["imported_from_session_id"] is None
    console = Console(record=True, width=250, color_system=None)
    monkeypatch.setattr(render, "console", console)
    entries = store.summaries(tmp_path)
    # 兼容旧版 fork 继承导入来源标记的日志。
    for entry in entries:
        if entry["session_id"] == imported_child:
            entry["imported_from_session_id"] = store.describe(imported)["imported_from_session_id"]
    render.render_tree(entries, current_session_id=grandchild)
    text = console.export_text()
    for sid in (source, child, grandchild, imported, imported_child):
        assert text.count(sid) == 1
    assert f"* {grandchild}" in text
    assert "来源轮次=1" in text and "已导入" in text
    assert text.index(source) < text.index(child) < text.index(grandchild)
    assert text.index(imported) < text.index(imported_child)
    assert text.count("已导入") == 1


def test_tree_handles_missing_sources_cycles_and_literal_labels(monkeypatch):
    def entry(sid, parent):
        return {"session_id": sid, "parent_session_id": parent, "name": "[red]原文[/red]",
                "stop_reason": "done", "step": 1}

    console = Console(record=True, width=250, color_system=None)
    monkeypatch.setattr(render, "console", console)
    render.render_tree([entry("node_a", "node_b"), entry("node_b", "node_a"), entry("orphan", "missing")])
    text = console.export_text()
    assert text.count("node_a") == text.count("node_b") == text.count("orphan") == 1
    assert "来源循环" in text and "来源不可见" in text
    assert "[red]原文[/red]" in text


async def test_tree_cli_and_chat_use_workspace_filter_and_preserve_logs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    store = SessionStore(tmp_path / "sessions")
    source = completed(store, tmp_path)
    child = store.fork(source)
    other = completed(store, tmp_path / "other")
    before = {sid: (store.root / f"{sid}.jsonl").read_bytes() for sid in store.list_sessions()}
    result = CliRunner().invoke(app, ["tree", "--sessions-dir", str(store.root), "--workspace", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert source in result.output and child in result.output and other not in result.output
    messages = iter(["/tree", f"/open {source}", "/session", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(messages)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await chat_cli.chat(config, session_id=child)
    text = capsys.readouterr().out
    assert f"* {child}" in text and f"已打开会话 {source}" in text
    assert other not in text
    for sid, original in before.items():
        assert (store.root / f"{sid}.jsonl").read_bytes() == original
