"""仅对临时合成项目运行，旁观真实请求，不替换返回流。"""

from dataclasses import replace
import json
import os
from pathlib import Path
import re
from uuid import uuid4

import pytest

from coding_agent.host import runtime as app
from coding_agent.plugins.memory.project import load
from coding_agent.plugins.memory.commands import after_turn, manage
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


async def test_live_project_memory(tmp_path, monkeypatch):
    if not os.environ.get("AGENT_API_KEY", "").strip():
        pytest.skip("需要在进程中配置真实 API。")
    home = tmp_path / "home"
    settings = home / ".coding-agent/settings.json"
    settings.parent.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(tmp_path)
    a, b = tmp_path / "A", tmp_path / "B"
    for path in (a, b):
        (path / ".git").mkdir(parents=True)

    def grants(*paths):
        settings.write_text(json.dumps({"memoryProjects": {str(path): True for path in paths}}))

    grants(a, b)
    original = Config.from_env(workspace=str(a), session_dir=str(tmp_path / "sessions"),
                               trust_project_extensions=False, trust_project_resources=False)
    config = replace(original, enabled_plugins=("builtin.memory",), allowed_tools=("memory",),
                     no_skills=True, use_summary=False, max_steps=2, model_max_retries=0)
    other = config.for_workspace(b)
    store = SessionStore(config.session_dir)
    marker, replacement = (f"UNIT-{uuid4().hex[:12]}" for _ in range(2))
    before = f"以后本项目测试标签统一使用 {marker}"
    after = f"以后本项目测试标签统一使用 {replacement}"
    requests = []
    stream = app.requests.stream_chat

    async def observe(messages, schemas, **kwargs):
        requests.append((str(messages), [s["function"]["name"] for s in schemas]))
        async for event in stream(messages, schemas, **kwargs):
            yield event

    monkeypatch.setattr(app.requests, "stream_chat", observe)
    initial = "以后本会话只需回复收到，我会提供项目测试标签。请勿使用工具。"
    first = await app.run_task(initial, config, store=store)
    assert first.finished and len(requests) == 1
    args = dict(config=config, store=store, session_id=first.session_id, temporary=False, state={})
    assert not await after_turn(initial, **args)
    assert not args["state"]
    await manage("auto on", **args)
    second = await app.submit_turn(first.session_id, before, config, store=store)
    assert second.finished and len(requests) == 2
    preview = await after_turn(before, **args)
    assert before in preview and "第 2 轮" in preview
    assert not load(config).entries

    async def probe(target, expected="", *, authorized=True):
        count = len(requests)
        result = await app.run_task("只依据本轮系统中的项目笔记，原样回复项目测试标签。"
                                    "没有笔记时只回复 NONE。不要调用工具。", target, store=store)
        assert result.finished and len(requests) == count + 1
        wire, tools = requests[-1]
        assert ("memory" in tools) == authorized
        assert (marker in wire, replacement in wire) == (expected == marker, expected == replacement)
        assert (expected or "NONE") in result.messages[-1]["content"]

    async def accept(command, choice=""):
        preview = await manage(command, **args)
        confirmation = re.search(r"confirm [0-9a-f]{8}", preview)[0]
        await manage(confirmation + choice, **args)

    await manage("reject", **args)
    await manage("auto off", **args)
    assert len(requests) == 2
    assert not load(config).entries
    await probe(config)
    await accept("propose " + before)
    note, = load(config).entries
    assert note.text == before
    await probe(config, marker)
    await probe(other)
    assert not load(other).entries
    await accept("propose " + after, " replace " + note.id)
    assert [n.text for n in load(config).entries] == [after]
    await probe(config, replacement)
    grants(b)
    with pytest.raises(ValueError):
        await manage("list", **args)
    await probe(config, authorized=False)
    grants(a, b)
    assert load(config).entries[0].text == after
    await accept("forget " + after)
    assert load(config).revision == 3 and not load(config).entries
    await probe(config)
    assert any(m["role"] == "user" and marker in m["content"] for m in store.load(first.session_id).messages)
    assert len(requests) == 8
