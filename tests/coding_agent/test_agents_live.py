"""真实请求只发送临时工程。输出仅包含相对时间、状态和计数。"""

import asyncio
from contextvars import ContextVar
from dataclasses import replace
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx2
import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.security import security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host import runner
from tests.coding_agent.test_delegation_live import actions


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    if not os.getenv("AGENT_API_KEY", "").strip():
        pytest.skip("未配置真实 API。")
    home, repo = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    repo.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(repo)
    cfg = Config.from_env(workspace=str(repo), session_dir=str(tmp_path / "sessions"),
                          trust_project_resources=False, trust_project_extensions=False)
    cfg = replace(cfg, allowed_tools=("delegate_task", "read"), no_skills=True, auto_delegate=False,
                  use_summary=False, max_steps=3, model_max_retries=0, security_audit=True,
                  max_parallel_calls=2, max_model_requests=6, max_tool_calls=6)
    store = SessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    sessions = ContextVar("member")
    measured = runner.measured_stream
    send = httpx2.AsyncClient.send
    origin = monotonic()
    timings, schemas = {}, []

    async def observed(stream, messages, tools, **kwargs):
        token = sessions.set(kwargs["session_id"])
        schemas.append({s["function"]["name"] for s in tools})
        response = measured(stream, messages, tools, **kwargs)
        try:
            async for event in response:
                yield event
        finally:
            await response.aclose()
            sessions.reset(token)

    async def request(client, *args, **kwargs):
        interval = [monotonic() - origin, None, None]
        timings.setdefault(sessions.get(), []).append(interval)
        try:
            response = await send(client, *args, **kwargs)
            interval[2] = response.status_code
            return response
        finally:
            interval[1] = monotonic() - origin

    monkeypatch.setattr(runner, "measured_stream", observed)
    monkeypatch.setattr(httpx2.AsyncClient, "send", request)
    return cfg, store, parent, timings, schemas


async def test_live_parallel_read_group(isolated):
    cfg, store, parent, timings, schemas = isolated
    markers = uuid4().hex, uuid4().hex
    files = {"entry.py": f"# {markers[0]}\nfrom calc import ratio\nprint(ratio(3, 0))\n",
             "calc.py": f"# {markers[1]}\ndef ratio(x, y):\n    return x / y\n"}
    root = Path(cfg.workspace)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    items = [
        dict(item_id="map", role="explore", task="仅用一次 read 读取 entry.py。只报告 ratio 的调用点，"
             "包含相对路径、行号、完整调用表达式和文件首行完整标记。"),
        dict(item_id="risk", role="review", task="仅用一次 read 读取 calc.py。报告除零缺陷的文件名、行号、"
             "触发条件、Python 异常类名和文件首行完整标记。"),
    ]
    async with asyncio.timeout(150):
        group = await app.send_group(parent, items, cfg, store=store)
    store = SessionStore(cfg.session_dir)
    usage = security_report(store, parent)
    rows = group["items"]
    ids = [r["child_session_id"] for r in rows]
    print("group", group["status"], "model", usage["model"], "tool", usage["tool"],
          "HTTP dispatch to headers (s)", [timings.get(child) for child in ids])
    assert group["status"] == "succeeded" and group["delivered"]
    assert [i["item_id"] for i in rows] == ["map", "risk"] and len(set(ids)) == 2
    assert [group] == await app.list_groups(parent, cfg, store=store)
    assert not await app.deliver_group(parent, group["group_id"], cfg, store=store)
    state = store.load(parent)
    assert state.step == 1 and state.finished and not store.metrics(parent)
    assert not (state.tokens_in or state.tokens_out or usage["parallel"])
    assert usage["model"] == len(schemas) == sum(map(len, timings.values()))
    assert all(s == {"read"} for s in schemas)
    assert usage["tool"] == 4 and set(timings) == set(ids)
    first, second = [timings[sid][0] for sid in ids]
    assert max(first[0], second[0]) < min(first[1], second[1])
    for index, (row, name) in enumerate(zip(rows, files)):
        sid = ids[index]
        assert all(call[2] == 200 for call in timings[sid])
        assert actions(store.load(sid)) == [("read", name)]
        assert usage["children"][sid] == {"model": len(store.metrics(sid)), "tool": 1}
        assert row["evidence"] == f"{sid}#{len(store.load(sid).messages)}"
        body = row["body"]
        assert name in body and "3" in body and markers[index] in body and markers[1-index] not in body
        assert body in state.messages[-2 + index]["content"]
        assert (root / name).read_text(encoding="utf-8") == files[name]
    assert "ratio(3,0)" in rows[0]["body"].replace(" ", "")
    assert "ZeroDivisionError" in rows[1]["body"]
    assert {p.name for p in root.iterdir()} == set(files)


async def test_live_stop_before_queued_request(isolated):
    cfg, store, parent, timings, _ = isolated
    items = [dict(item_id=role, role=role, task="无需工具。请简述二分查找的适用条件和边界情况。")
             for role in ("explore", "review", "plan")]
    turn = asyncio.create_task(app.send_group(parent, items, cfg, store=store))
    try:
        async with asyncio.timeout(60):
            while len(timings) < 2 and not turn.done():
                await asyncio.sleep(.01)
            view, = await app.list_groups(parent, cfg, store=store)
            assert len(timings) == 2 and view["items"][-1]["status"] == "queued"
            assert await app.stop_group(store, parent, view["group_id"])
            group = await turn
            await asyncio.sleep(.25)
        usage = security_report(store, parent)
        print("stop", group["status"], "model", usage["model"], "tool", usage["tool"], "parallel", usage["parallel"])
        assert group["status"] == "cancelled" and usage["parallel"] == 0
        assert usage["model"] == usage["tool"] == sum(map(len, timings.values())) == 2
        assert group["items"][-1]["child_session_id"] not in timings
        assert [group] == await app.list_groups(parent, cfg, store=SessionStore(cfg.session_dir))
    finally:
        turn.cancel()
        await asyncio.gather(turn, return_exceptions=True)
