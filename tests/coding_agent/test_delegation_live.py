"""真实 API 委派。仅给模型临时工程，不授权任何审批请求。"""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.security import security_report
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.host.shell.bash_options import BashOptions
from coding_agent.plugins.subagent.api import list_children, stop_child


@pytest.fixture
def live(api_config, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "repo"
    workspace.mkdir()
    cfg = replace(api_config.for_workspace(workspace), no_skills=True, use_summary=False,
                  max_steps=5, max_model_requests=9, max_tool_calls=6, model_max_retries=0,
                  allowed_tools=("delegate_task", "read", "write"), security_audit=True,
                  trust_project_resources=False, trust_project_extensions=False)
    return cfg, SessionStore(cfg.session_dir)


def actions(state):
    functions = (c["function"] for m in state.messages for c in m.get("tool_calls") or [])
    return [(fn["name"], json.loads(fn["arguments"]).get("path")) for fn in functions]


async def no_approval(*_):
    pytest.fail("文件任务不应请求审批")


@pytest.mark.parametrize("interrupt", [False, True], ids=["normal", "redeliver"])
async def test_live_delegate_file_roundtrip(live, interrupt):
    cfg, store = live
    root = Path(cfg.workspace)
    marker = uuid4().hex
    (root / "input.txt").write_text(marker, encoding="utf-8")
    task = ("请只调用一次 delegate_task，任务说明原样传达给子 Agent："
            "‘先用 read 读取 input.txt，将其中唯一一行标记用 write 原样写入 copy.txt，"
            "最后只返回标记。’主 Agent 不要自己操作文件，不要再调其他工具，"
            "拿到子任务结果后只回复该标记。")

    def observe(event):
        result = event.data.get("result")
        if interrupt and event.kind == "tool_end" and result and result.meta.get("delegation_status") == "done":
            # 子会话已完成，在父级批次快照前主动打断，所有模型回复均来自 API。
            raise asyncio.CancelledError

    async with asyncio.timeout(180):
        turn = app.run_task(task, cfg, store=store, on_event=observe, choose_child_approval=no_approval)
        if interrupt:
            with pytest.raises(asyncio.CancelledError):
                await turn
            store = SessionStore(cfg.session_dir)
            parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
            before = store.load(child)
            row, = await list_children(store, parent)
            assert row["status"] == "done" and row["delivered"] is False
            with pytest.raises(UncertainSessionError):
                await app.resume_task(parent, cfg, store=store)
            assert await app.deliver_child(parent, child, cfg, store=store)
            assert not await app.deliver_child(parent, child, cfg, store=store)
            state = await app.resume_task(parent, cfg, store=store, choose_child_approval=no_approval)
            assert store.load(child) == before
        else:
            state = await turn

    row, = await list_children(SessionStore(cfg.session_dir), state.session_id)
    child = store.load(row["child_session_id"])
    assert state.finished and child.finished and row["status"] == "done" and row["delivered"] is True
    assert actions(state) == [("delegate_task", None)]
    # 允许写后只读核对产物，禁止重复写入或读取其他路径。
    calls = actions(child)
    assert calls[:2] == [("read", "input.txt"), ("write", "copy.txt")]
    assert all(call == ("read", "copy.txt") for call in calls[2:])
    result, = [m for m in state.messages if m["role"] == "tool"]
    assert row["call_id"] == result["tool_call_id"] and "copy.txt" in row["changes"]
    assert marker in result["content"] and marker in row["body"] and marker in state.messages[-1]["content"]
    assert (root / "copy.txt").read_text(encoding="utf-8").strip() == marker
    assert (root / "input.txt").read_text(encoding="utf-8") == marker


@pytest.mark.parametrize("mode", ["stop", "revoke"])
async def test_live_two_groups_while_waiting_for_approval(live, mode):
    cfg, store = live
    root = Path(cfg.workspace)
    marker = uuid4().hex
    (root / "other.txt").write_text(marker, encoding="utf-8")
    command = "printf pending > approval.txt # rm"

    def only_fixture(context):
        if context["command"] != command or context["cwd"] != str(root):
            raise ValueError("仅允许本测试的固定审批请求")
        return context

    guarded = replace(cfg, allowed_tools=("delegate_task", "bash"),
                      bash_options=BashOptions(spawn_hook=only_fixture, spawn_hook_is_pure=True))
    waits = asyncio.get_running_loop().create_future()
    other_started = asyncio.get_running_loop().create_future()

    async def wait_for_user(child, details):
        waits.set_result((child, details["arguments"]["command"]))
        await asyncio.Future()  # 始终不批准，由测试中止

    def observe(event):
        if event.kind == "tool_update" and not other_started.done():
            other_started.set_result((event.session_id, event.data["result"].meta["child_session_id"]))

    task = ("只调用一次 delegate_task，完整转交以下要求给子 Agent："
            f"‘必须只用 bash 提交一次命令，保留末尾注释，命令是：{command}’。"
            "父任务不得运行命令、重试或再次委派。如子任务已停止，仅回复 STOPPED。")
    work = asyncio.create_task(app.run_task(task, guarded, store=store, choose_child_approval=wait_for_user))
    workers = [work]
    try:
        async with asyncio.timeout(180):
            done, _ = await asyncio.wait([work, waits], return_when=asyncio.FIRST_COMPLETED)
            assert waits in done
            child, actual = waits.result()
            assert actual == command
            parent = store.delegated_from(child)
            row, = await list_children(store, parent)
            assert row["status"] == "waiting_approval" and not row["delivered"]
            second = asyncio.create_task(app.run_task(
                "只委派一次 delegate_task 给子 Agent：用 read 读取 other.txt，仅返回其中的标记。"
                "父任务不能读写文件，只能转述子任务返回的标记。",
                replace(cfg, allowed_tools=("delegate_task", "read")), store=store,
                on_event=observe, choose_child_approval=no_approval))
            workers.append(second)
            done, _ = await asyncio.wait([second, other_started], return_when=asyncio.FIRST_COMPLETED)
            assert other_started in done and not work.done()
            other, sibling = other_started.result()
            assert not await stop_child(store, other, child)
            with pytest.raises(ValueError):
                await list_children(store, other, child)
            if mode == "revoke":
                (Path.home() / ".coding-agent" / ("STOP-" + parent)).touch()
                with pytest.raises(asyncio.CancelledError):
                    await work
                with pytest.raises(UncertainSessionError):
                    store.load(parent)
            else:
                assert await stop_child(store, parent, child)
                state = await work
                assert state.finished and "STOPPED" in state.messages[-1]["content"]
                assert actions(state) == [("delegate_task", None)]
            state = await second
            assert state.finished and marker in state.messages[-1]["content"]
            assert actions(state) == [("delegate_task", None)]
            assert actions(store.load(sibling)) == [("read", "other.txt")]
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    assert store.load(child).stop_reason == "cancelled" and not (root / "approval.txt").exists()
    assert not await stop_child(store, parent, child)
    row, = await list_children(store, parent)
    assert row["status"] == "cancelled" and row["delivered"] == (mode == "stop")
    for group, member in ((parent, child), (other, sibling)):
        with store.claim(group), store.claim(member):
            report = security_report(store, group)
            assert {e["session"] for e in report["events"]} == {group, member}
            assert not any(e["source"] == "approved_bash" for e in report["events"])
            assert report["tool"] == 2
            expected_parent = 2 if mode == "revoke" else 3
            assert report["model"] == (expected_parent if group == parent else 4)
