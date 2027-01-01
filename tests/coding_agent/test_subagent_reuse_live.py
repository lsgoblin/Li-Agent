"""真实 API 验证子会话的记忆、隔离和重开后的逐轮交付。"""

import asyncio
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.subagent.api import list_children
from coding_agent.host import runner
from tests.coding_agent.test_delegation_live import actions, live, no_approval


async def test_live_reuse_child_after_file_removal_and_reopen(live, monkeypatch):
    cfg, store = live
    cfg = replace(cfg, allowed_tools=("delegate_task", "read"), max_model_requests=16)
    marker = uuid4().hex
    source = Path(cfg.workspace) / "mark.txt"
    source.write_text(marker, encoding="utf-8")
    seen = defaultdict(list)
    measured = runner.measured_stream

    def observe(stream, messages, schemas, **kwargs):
        # 仅观察交给真实适配器的消息，不保存请求正文和凭据。
        seen[kwargs["session_id"]].append(marker in str(messages))
        return measured(stream, messages, schemas, **kwargs)

    monkeypatch.setattr(runner, "measured_stream", observe)
    options = dict(choose_child_approval=no_approval)
    async with asyncio.timeout(300):
        first = await app.run_task(
            "只调用一次 delegate_task 新建子会话 A，省略 child_session_id。"
            "完整传达：用 read 读取一次 mark.txt，在自己的对话里记住文件中唯一的标记，"
            "本次只回复“已记录”，不要透露标记。父任务不操作文件，只转述子任务回复。",
            cfg, store=store, **options,
        )
        parent = first.session_id
        row, = await list_children(store, parent)
        a = row["child_session_id"]
        previous = store.load(a)
        assert first.finished and previous.finished and row["turn"] == 1 and row["reusable"]
        assert actions(previous) == [("read", "mark.txt")] and seen[a] == [False, True]
        assert "已记录" in row["body"] and marker not in str(first.messages)
        source.unlink()

        second = await app.submit_turn(
            parent, "请只调用一次 delegate_task 新建独立子会话 B，省略 child_session_id。"
            "给它的任务是：不调用工具，只回复 B_READY。父任务只转述它的回复。",
            cfg, store=store, **options,
        )
        b, = set(store.list_sessions()) - {parent, a}
        isolated = store.load(b)
        assert second.finished and isolated.finished and "B_READY" in second.messages[-1]["content"]
        assert seen[b] == [False] and not actions(isolated) and not any(seen[parent])
        assert store.load(a) == previous

        for turn in (2, 3):
            if turn == 3:
                store = SessionStore(cfg.session_dir)
            state = await app.submit_turn(
                parent, f"第 {turn} 轮核对。必须只调用一次 delegate_task，child_session_id 指定为 {a}。"
                "task 原样传达：不要调用任何工具，只回复你第一轮从文件读取的标记。"
                "不要在 task 中包含答案或提示标记的值。父任务必须等待子任务完成并转述其回复。",
                cfg, store=store, **options,
            )
            current = store.load(a)
            assert state.finished and current.finished and marker in state.messages[-1]["content"]
            assert current.turn_start_step == previous.step and current.step == previous.step + 1
            assert current.messages[:len(previous.messages)] == previous.messages
            question, answer = current.messages[len(previous.messages):]
            assert question["role"] == "user" and marker not in str(question)
            assert answer["role"] == "assistant" and marker in answer["content"] and seen[a][-1]
            assert actions(current) == [("read", "mark.txt")]
            latest, = await list_children(store, parent, a)
            assert latest["turn"] == turn and latest["reusable"] and latest["delivered"]
            previous = current

    assert set(store.list_sessions()) == {parent, a, b} and store.load(b) == isolated
    assert not source.exists()
    calls = [c for m in state.messages for c in m.get("tool_calls") or []]
    replies = [m for m in state.messages if m["role"] == "tool"]
    assert len(calls) == len(replies) == 4
    rounds = [(a, 1, "已记录"), (b, 1, "B_READY"), (a, 2, marker), (a, 3, marker)]
    for call, reply, (child, turn, expected) in zip(calls, replies, rounds, strict=True):
        assert call["function"]["name"] == "delegate_task"
        args = json.loads(call["function"]["arguments"])
        assert args.get("child_session_id") == (child if turn > 1 else None)
        assert marker not in args["task"]
        saved, = await list_children(store, parent, child, turn=turn)
        assert saved["turn"] == turn and saved["status"] == "done" and saved["delivered"]
        assert saved["call_id"] == call["id"] == reply["tool_call_id"]
        assert expected in saved["body"] and expected in reply["content"]


async def test_live_direct_followup_returns_to_parent(live):
    cfg, store = live
    cfg = replace(cfg, allowed_tools=("delegate_task", "read"))
    marker = uuid4().hex
    async with asyncio.timeout(180):
        first = await app.run_task(
            "只调用一次 delegate_task 新建子会话，任务原样传达：记住标记 " + marker
            + "，不要调用工具，只回复 READY。父任务只转述回复。", cfg, store=store,
            choose_child_approval=no_approval)
        parent = first.session_id
        row, = await list_children(store, parent)
        child = row["child_session_id"]
        assert row["reusable"] and marker in store.load(child).messages[0]["content"]
        before = store.metrics(parent)
        result = await app.send_child(parent, child, "你之前记住的标记是什么？不调用工具，仅返回标记。",
                                      cfg, store=store, choose_child_approval=no_approval, on_update=lambda _: None)
        assert result.ok and marker in result.content
        assert store.metrics(parent) == before and store.load(parent).finished
        assert not actions(store.load(child))
        state = await app.submit_turn(parent, "请查看刚才定向委派的返回结果，不要调工具，只复述标记。",
                                      cfg, store=SessionStore(cfg.session_dir), choose_child_approval=no_approval)
        assert state.finished and marker in state.messages[-1]["content"]
        assert actions(state) == [("delegate_task", None)] * 2
        latest, = await list_children(store, parent, child)
        assert latest["turn"] == 2 and latest["reusable"] and latest["delivered"]
