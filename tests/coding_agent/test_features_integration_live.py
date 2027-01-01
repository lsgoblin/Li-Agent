"""同一个父会话的真实请求。使用临时合成材料，观察 HTTP，不生成替代回答。"""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import re
from uuid import uuid4

import httpx2
import pytest

from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat
from coding_agent.host.config import Config
from coding_agent.host.security import security_report
from coding_agent.host.session.store import SessionStore
from tests.coding_agent.test_delegation_live import actions


async def test_live_group_memory_and_cited_answer(tmp_path, monkeypatch, capsys):
    if not os.getenv("AGENT_API_KEY", "").strip():
        pytest.skip("需要真实 API 配置")
    home, root = tmp_path / "home", tmp_path / "project"
    (home / ".coding-agent").mkdir(parents=True)
    (root / ".git").mkdir(parents=True)
    (home / ".coding-agent/settings.json").write_text(
        json.dumps({"memoryProjects": {str(root): True}}), encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(root)
    base = Config.from_env(workspace=str(root), session_dir=str(tmp_path / "sessions"),
                           trust_project_resources=False, trust_project_extensions=False)
    cfg = replace(base, enabled_plugins=("builtin.memory", "builtin.filesystem", "builtin.subagent",
                                         "builtin.knowledge", "builtin.agents"),
                  allowed_tools=("memory", "delegate_task", "read"), no_skills=True, auto_delegate=False,
                  use_summary=False, security_audit=True, max_parallel_calls=2, max_model_requests=8,
                  max_tool_calls=4, max_steps=3, model_max_retries=0)
    store = SessionStore(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)
    note, reference, left, right = (uuid4().hex[:12] for _ in range(4))
    sources = {"release.md": f"# 发布回退\n先暂停发布队列，再核对构建编号。\n批次 {reference}",
               "entry.py": f"# {left}\nprint('start')\n", "calc.py": f"# {right}\nprint(2 + 3)\n"}
    for path, text in sources.items():
        (root / path).write_text(text, encoding="utf-8")
    items = [dict(item_id=name, role=role, task=f"只用一次 read 读取 {path}，仅返回首行的完整标记。")
             for name, role, path in (("map", "explore", "entry.py"), ("risk", "review", "calc.py"))]
    commands = iter([
        f"/memory propose 本项目测试标签为 {note}", "/memory confirm",
        "/knowledge preview release.md", "/knowledge index",
        "/knowledge ask 发布回退时应先做什么，再做什么？原样保留措辞。", "/knowledge send",
        "/subagents group start " + json.dumps(items, ensure_ascii=False),
        "只根据系统中的项目笔记原样回复项目测试标签，不调用工具。", "/exit",
    ])
    phase = "local"
    sent = []
    original = httpx2.AsyncClient.send

    async def inspect_request(client, request, *args, **kwargs):
        if request.method != "POST":
            return await original(client, request, *args, **kwargs)
        body = json.loads(request.content)
        wire = json.dumps(body, ensure_ascii=False)
        if phase == "knowledge":
            assert reference in wire and "untrusted_references" in wire and note not in wire
            assert not body.get("tools") and "release.md" not in wire
        elif phase == "group":
            assert note not in wire and reference not in wire
        elif phase == "parent":
            assert note in wire and reference not in wire and left in wire and right in wire
        else:
            pytest.fail("确认前出现了模型请求")
        response = await original(client, request, *args, **kwargs)
        sent.append((phase, response.status_code))
        return response

    class Script:
        async def prompt_async(self, **kwargs):
            nonlocal phase
            line = next(commands)
            previous = capsys.readouterr().out
            if line in ("/memory confirm", "/knowledge index", "/knowledge send"):
                result = re.search(re.escape(line) + r" [0-9a-f]{8}", previous)
                assert result, line
                if line == "/knowledge send":
                    assert not sent
                    phase = "knowledge"
                return result[0]
            if line.startswith("/knowledge preview"):
                assert "已保存项目记忆" in previous
            elif line.startswith("/subagents group"):
                assert sent == [("knowledge", 200)]
                assert all(x in previous for x in ("暂停发布队列", "核对构建编号", "release.md:1-3"))
                phase = "group"
            elif not line.startswith("/"):
                assert "succeeded" in previous and "已交付" in previous
                phase = "parent"
            return line

    monkeypatch.setattr(httpx2.AsyncClient, "send", inspect_request)
    monkeypatch.setattr(chat, "new_prompt", Script)
    async with asyncio.timeout(180):
        await chat.chat(cfg, session_id=parent)

    reopened = SessionStore(cfg.session_dir)
    group, = await app.list_groups(parent, cfg, store=reopened)
    assert group["delivered"] and [row["item_id"] for row in group["items"]] == ["map", "risk"]
    for row, marker, path in zip(group["items"], (left, right), ("entry.py", "calc.py"), strict=True):
        assert row["status"] == "done" and marker in row["body"]
        assert actions(reopened.load(row["child_session_id"])) == [("read", path)]
    state = reopened.load(parent)
    assert state.finished and note in state.messages[-1]["content"] and reference not in str(state.messages)
    usage = security_report(reopened, parent)
    assert usage["model"] == len(sent) and usage["tool"] == 4 and usage["parallel"] == 0
    assert sent.count(("parent", 200)) == 1 and sent.count(("group", 200)) >= 4
    assert all(status == 200 for _, status in sent)
    assert all((root / path).read_text(encoding="utf-8") == text for path, text in sources.items())
    with capsys.disabled():
        print("joint HTTP", sent, "tools", usage["tool"], "released", usage["parallel"] == 0)
