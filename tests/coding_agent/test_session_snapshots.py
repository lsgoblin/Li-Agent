"""单次回放的运行前检查和历史读取。"""

import pytest

from coding_agent.host import runtime as app
from coding_agent.host import builder
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from test_session_recovery import tool_state


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
async def test_preflight_uses_one_replay_and_preserves_error_order(tmp_path, monkeypatch, store_type):
    store = store_type(tmp_path / "sessions")
    sid = store.new_session("修改文件", workspace=tmp_path, initial_model="missing")
    store.begin_tools(sid, tool_state(sid))
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="local")
    reads = []
    read = store._read

    def track(session_id):
        reads.append(session_id)
        return read(session_id)

    monkeypatch.setattr(store, "_read", track)
    for operation in (app.compact_session, app.summarize_branch):
        with pytest.raises(ValueError, match="会话所选模型不在当前配置"):
            await operation(sid, config, store=store)
    with pytest.raises(UncertainSessionError):
        await app.resume_task(sid, config, store=store)
    with pytest.raises(UncertainSessionError):
        await app.submit_turn(sid, "继续", config, store=store)
    assert reads == [sid] * 4
    assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"
    with pytest.raises(UncertainSessionError):
        store.load(sid)


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
async def test_resume_preflight_preserves_workspace_and_state(tmp_path, monkeypatch, store_type):
    store = store_type(tmp_path / "sessions")
    sid = store.new_session("继续", workspace=tmp_path)
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="local")
    expected = store.load(sid)
    read = store._read
    reads = []

    def track(session_id):
        reads.append(session_id)
        return read(session_id)

    async def run(task, *, initial_state, **options):
        assert task == "继续"
        return initial_state

    discover_skills = builder.discover_skills

    def discover(bound):
        assert bound.workspace == str(tmp_path.resolve())
        return discover_skills(bound)

    monkeypatch.setattr(store, "_read", track)
    monkeypatch.setattr(builder, "discover_skills", discover)
    monkeypatch.setattr(app, "run", run)
    assert await app.resume_task(sid, config, store=store) == expected
    assert reads == [sid]


def test_history_reads_one_log_and_excludes_torn_tail(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from test_message_fork import history

    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    path = store.root / f"{sid}.jsonl"
    original = path.read_bytes()
    with path.open("ab") as file:
        file.write(b'{"name":')
    opened = []
    open_file = Path.open

    def track(self, *args, **kwargs):
        if self == path:
            opened.append(self)
        return open_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    assert store.history(sid)
    assert store.user_history(sid)
    assert store.message_nodes(sid)
    assert store.fork(sid, node=1)
    exported = store.export(sid, tmp_path / "history.jsonl")
    assert opened == [path] * 5
    assert list(map(json.loads, exported.read_bytes().splitlines())) == list(map(json.loads, original.splitlines()))
