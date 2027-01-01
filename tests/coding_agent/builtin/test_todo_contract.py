from dataclasses import replace

import pytest

from coding_agent.host.commands import dispatch
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from tests.coding_agent.builtin.test_plan_todo import host


async def test_session_task_validation_and_isolation(host):
    cfg = replace(host, enabled_plugins=("builtin.todo",))
    agent = await AgentBuilder.build(cfg)
    store = SessionStore(cfg.session_dir)
    session = store.new_session("sample", workspace=cfg.workspace)
    with pytest.raises(ValueError):
        dispatch("/todo", [], cfg, store, None)
    with pytest.raises(ValueError):
        dispatch("/todo", ["extra"], cfg, store, session)
    row = {"task": "保存", "status": "in_progress"}
    with store.claim(session):
        async with agent.turn([], activate=False) as preview:
            assert not (await preview.registry.get("todo").execute(items=[row])).ok
        async with agent.turn([]) as turn:
            execute = turn.registry.get("todo").execute
            assert (await execute(items=[row])).ok
            for invalid in ([row] * 101, [dict(row, task=" ")], [dict(row, task="a" * 501)],
                            [dict(row, status="finished")], [dict(row, extra=True)], {}):
                assert not (await execute(items=invalid)).ok
                assert (await execute()).content == "[in_progress] 保存"
        assert not (await execute(items=[])).ok
    hidden = replace(cfg, allowed_tools=())
    assert dispatch("/todo", [], hidden, store, session)[1] == "[in_progress] 保存"
    with store.claim(session):
        async with agent.turn([]) as turn:
            assert (await turn.registry.get("todo").execute(items=[])).ok
    assert dispatch("/todo", [], cfg, store, session)[1] == "暂无任务"


@pytest.mark.parametrize("settings, child", [
    ({"permissions": "workspace-write"}, False), ({"read_only": True}, False),
    ({"plan_mode": True}, False), ({"allowed_tools": ()}, False), ({}, True),
])
async def test_tool_and_hint_share_scope(host, settings, child):
    cfg = replace(host, enabled_plugins=("builtin.todo",), **settings)
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([], delegated=child) as caps:
        assert "todo" not in caps.registry.names()
        assert "Track session progress" not in caps.preview.text
