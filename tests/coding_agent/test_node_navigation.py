import asyncio
from dataclasses import replace
from copy import deepcopy

import pytest
from typer.testing import CliRunner

from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.main import app as cli_app
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from test_message_fork import history


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
def test_all_nodes_include_safe_tool_boundary_and_user_edit(tmp_path, store_type):
    store = store_type(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    before = store.load(sid)
    nodes = store.message_nodes(sid)
    assert [n["mode"] for n in nodes] == ["edit", "blocked", "continue", "edit", "continue", "edit", "continue"]
    child = store.fork(sid, node=3, summary=True)
    state = store.load(child)
    assert store.navigation_pending(child) and not state.finished and state.stop_reason == "steered"
    assert state.messages == before.messages[:3]
    assert state.step == 1 and state.turn_start_step == 0 and state.tokens_in == 10
    assert state.summary == "" and store.describe(child)["parent_node"] == 3
    with store.claim(child):
        assert store.branch_source(child) == before.messages[3:]
        for invalid in (deepcopy(state), replace(state, messages=[*state.messages, {"role": "assistant", "content": "不能执行"}])):
            with pytest.raises(ValueError, match="等待新的"):
                store.append_step(child, invalid)
        ready = state.steer("新的方向")
        store.append_step(child, ready)
    assert not store.navigation_pending(child)
    assert store.load(child).turn_start_step == 0 and store.load(sid) == before
    edited = store.fork(sid, node=4)
    assert store.draft_prompt(edited) == "方向调整\n保留中文"
    done = store.fork(sid, node=5)
    assert store.load(done).finished and not store.navigation_pending(done)
    assert store.load(done).next_turn("新的追问").turn_start_step == 2


def test_middle_of_multi_tool_batch_cannot_be_selected(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path)
    state = store.load(sid)
    state.step = 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": name, "type": "function", "function": {"name": "read", "arguments": "{}"}}
        for name in ("a", "b")]})
    store.begin_tools(sid, state)
    with pytest.raises(UncertainSessionError):
        store.fork(sid, node=1)
    state.messages.extend({"role": "tool", "tool_call_id": name, "content": "结果"} for name in ("a", "b"))
    store.append_step(sid, state)
    state.messages.append({"role": "assistant", "content": "完成"})
    state.step = 2
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    assert [n["mode"] for n in store.message_nodes(sid)] == ["edit", "blocked", "blocked", "continue", "continue"]
    for node in (2, 3):
        with pytest.raises(ValueError, match="批次必须完整"):
            store.fork(sid, node=node)
    child = store.fork(sid, node=4)
    assert store.navigation_pending(child) and len(store.load(child).messages) == 4


async def test_navigation_reopens_imports_and_blocks_automatic_execution(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, node=3)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path))
    cli.check_open(store, child)
    with pytest.raises(ValueError, match="不能 resume"):
        await app.resume_task(child, config, store=store)
    with pytest.raises(ValueError, match="不能 compact"):
        await app.compact_session(child, config, store=store)
    with pytest.raises(ValueError, match="等待新的"):
        store.begin_tools(child, store.load(child))
    archive = store.export(child, tmp_path / "navigation.jsonl")
    imported = store.import_session(archive)
    assert store.navigation_pending(imported)
    assert store.load(imported) == replace(store.load(child), session_id=imported)
    assert "navigation" in store.export(child, tmp_path / "navigation.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("node", [0, -1, True, 99])
def test_invalid_nodes_do_not_publish(tmp_path, node):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    with pytest.raises(ValueError):
        store.fork(sid, node=node)
    with pytest.raises(ValueError):
        store.fork(sid, node=3, turn=1)
    with pytest.raises(ValueError):
        store.fork(sid, node=3, message=1)
    assert store.list_sessions() == [sid]


async def test_offline_node_cli_and_chat(tmp_path, monkeypatch, capsys):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    runner = CliRunner()
    result = runner.invoke(cli_app, ["history", sid, "--all", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0 and "node=3" in result.output and "不可选" in result.output
    result = runner.invoke(cli_app, ["fork", sid, "--node", "3", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    commands = iter(["/history --all", "/fork --node 3", "/session", "/tree", "/exit"])

    class Input:
        async def prompt_async(self):
            return next(commands)

    monkeypatch.setattr(cli, "new_prompt", Input)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await cli.chat(config, session_id=sid)
    children = [s for s in store.list_sessions() if s != sid]
    assert len(children) == 2 and all(store.navigation_pending(s) for s in children)
    assert "来源节点=3" in capsys.readouterr().out


async def test_live_node_navigation_continues_without_replaying_tools(api_config, tmp_path, monkeypatch):
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    (tmp_path / "note.txt").write_text("LARCH-527", encoding="utf-8")
    async with asyncio.timeout(90):
        source = await app.run_task("Read note.txt once using read. Then reply with the code in it.", config, store=store)
        assert source.finished
        point = next(n["node"] for n in store.message_nodes(source.session_id) if n["role"] == "tool" and n["mode"] == "continue")
        commands = iter([f"/fork --node {point}", "Do not use tools. Reply only with the code from the earlier tool result.", "/exit"])

        class Input:
            async def prompt_async(self):
                return next(commands)

        monkeypatch.setattr(cli, "new_prompt", Input)
        await cli.chat(config, session_id=source.session_id)
        [child] = [s for s in store.list_sessions() if s != source.session_id]
        final = store.load(child)
        assert final.finished and "LARCH-527" in final.messages[-1]["content"]
        assert len([m for m in final.messages if m["role"] == "tool"]) == len([m for m in source.messages[:point] if m["role"] == "tool"])
        assert final.turn_start_step == 0 and not store.navigation_pending(child)
        commands = iter(["Do not use tools. Repeat the code only.", "/exit"])
        await cli.chat(config, session_id=child)
        assert "LARCH-527" in store.load(child).messages[-1]["content"]
        assert store.load(source.session_id) == source
