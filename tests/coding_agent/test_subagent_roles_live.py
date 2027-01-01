"""真实委派与显式角色。只发送临时项目的随机标记，不开放 Shell。"""

import asyncio
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.subagent.api import list_children
from coding_agent.host import runner
from tests.coding_agent.test_delegation_live import live, no_approval


async def test_live_role_selection_and_direct_reopen(live, monkeypatch):
    cfg, store = live
    cfg = replace(cfg, allowed_tools=("delegate_task", "read", "write"), max_model_requests=12)
    seen = []
    measured = runner.measured_stream

    def observe(stream, messages, schemas, **kwargs):
        config = kwargs["config"]
        seen.append((kwargs["session_id"], config.model, {s["function"]["name"] for s in schemas}))
        return measured(stream, messages, schemas, **kwargs)

    monkeypatch.setattr(runner, "measured_stream", observe)
    marker = uuid4().hex
    source = Path(cfg.workspace) / "sample.py"
    source.write_text(f"# {marker}\ndef ratio(a, b):\n    return a / b\n", encoding="utf-8")
    async with asyncio.timeout(200):
        state = await app.run_task(
            "请直接调用一次 delegate_task，把只读代码审查交给最合适的内置角色。"
            "必须指定 role，不指定 model。子任务：仅用 read 检查 sample.py，找出除零缺陷，"
            "报告触发条件、异常类型和文件首行的完整标记。"
            "主会话不要读写文件，收到结果后直接转述。",
            cfg, store=store, choose_child_approval=no_approval)
        parent = state.session_id
        row, = await list_children(store, parent)
        child = row["child_session_id"]
        assert state.finished and row["role"] == "review" and row["reusable"]
        assert "ZeroDivisionError" in row["body"] and marker in row["body"] and marker in state.messages[-1]["content"]
        source.unlink()
        store = SessionStore(cfg.session_dir)
        result = await app.send_child(parent, child, "不要使用工具，只复述第一次读取的标记。",
                                      replace(cfg, auto_delegate=False), store=store,
                                      choose_child_approval=no_approval, on_update=lambda _: None)
        assert result.ok and marker in result.content
        assert all(model == cfg.model and tools == {"read"} for sid, model, tools in seen if sid == child)
        assert sum(sid == parent for sid, _, _ in seen) == 2


async def test_live_manual_role_second_model(live):
    cfg, store = live
    alternatives = [name for name in cfg.fallback_models if name != cfg.model and name in cfg.model_catalog
                    and replace(cfg, model=name).endpoint_id == cfg.endpoint_id
                    and (cfg.subagent_models is None or name in cfg.subagent_models)]
    if not alternatives:
        pytest.skip("没有获授权的同端点备用模型。")
    cfg = replace(cfg, auto_delegate=False)
    marker = uuid4().hex
    path = Path.home() / ".coding-agent/presets"
    path.mkdir()
    (path / "probe.toml").write_text(
        f'role = "Reply only with the following token: {marker}"\nallowed_tools = []\n'
        'read_only = true\nmax_model_requests = 2\n', encoding="utf-8")
    parent = app.new_delegation_parent(cfg, store)
    async with asyncio.timeout(120):
        result = await app.send_child(parent, None, "Follow your assigned role. Return its token only.",
                                      cfg, role="probe", model=alternatives[0], store=store,
                                      choose_child_approval=no_approval, on_update=lambda _: None)
    row, = await list_children(store, parent)
    assert result.ok and marker in row["body"] and row["model"] == alternatives[0]
    assert not store.snapshot(parent).header["request_metrics"]
    metrics = store.snapshot(row["child_session_id"]).header["request_metrics"]
    assert len(metrics) == 1 and metrics[0]["model"] == alternatives[0]


async def test_live_role_budget_and_effort(live, monkeypatch):
    cfg, store = live
    if cfg.protocol not in ("openai", "responses"):
        pytest.skip("当前模型没有推理档位入口。")
    profile = cfg.model_profiles.get(cfg.model)
    levels = profile.reasoning_efforts if profile else None
    if levels == ():
        pytest.skip("模型未开放推理强度。")
    effort = levels[0] if levels else "high"
    directory = Path.home() / ".coding-agent/presets"
    directory.mkdir()
    (directory / "budget.toml").write_text(
        f'role="Return OK and do not use tools."\nallowed_tools=[]\nreasoning_effort="{effort}"\n'
        f'model="{cfg.model}"\nmax_model_requests=1\n', encoding="utf-8")
    seen = []
    name = "stream_chat" if cfg.protocol == "openai" else "stream_responses"
    adapter = getattr(app, name)

    def capture(*args, **kwargs):
        seen.append(kwargs.get("reasoning_effort"))
        return adapter(*args, **kwargs)

    monkeypatch.setattr(app, name, capture)
    parent = app.new_delegation_parent(cfg, store)
    opts = dict(choose_child_approval=no_approval, on_update=lambda _: None)
    async with asyncio.timeout(120):
        result = await app.send_child(parent, None, "Reply OK.", cfg, role="budget", store=store, **opts)
        assert result.ok and result.meta["model_source"] == "role" and "OK" in result.content
        child = result.meta["child_session_id"]
        reopened = SessionStore(cfg.session_dir)
        second = await app.send_child(parent, child, "again", cfg, store=reopened, **opts)
        assert not second.ok and "预算" in second.content and seen == [effort]
        assert reopened.snapshot(child).header["delegation_turn"] == 1
