"""真实请求仅携带临时目录中的随机文本。记录实际对外工具声明。"""

import asyncio
from dataclasses import replace
import io
import json
from pathlib import Path
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from coding_agent.host import runtime as app
from coding_agent.host.main import app as cli
from coding_agent.plugins.entry.rpc.rpc import RpcServer, _Writer
from coding_agent.host.session.store import SessionStore
from coding_agent.plugin_runtime.profile import HarnessProfile
from coding_agent.host.profiles import read_profile
from coding_agent.sdk import AgentSession


def test_live_minimal_reopen_and_missing_model(api_config, tmp_path, monkeypatch):
    home, root = tmp_path / "home", tmp_path / "project"
    root.mkdir()
    marker = uuid4().hex
    (root / "id.txt").write_text(marker)
    monkeypatch.chdir(root)
    monkeypatch.setattr(Path, "home", lambda: home)
    settings = home / ".coding-agent"
    settings.mkdir(parents=True)
    (settings / "profiles.toml").write_text(
        '[profile.terminal]\npreset="minimal"\n'
        '[profile.unavailable]\npreset="minimal"\n'
        '[profile.unavailable.models]\nopenai="builtin.model.missing"\n')
    if api_config.protocol != "openai":
        pytest.skip("此用例观察兼容协议的工具声明")
    requests = []
    transmit = app.requests.stream_chat

    def observed(messages, tools, **kwargs):
        requests.append([tool["function"]["name"] for tool in tools])
        return transmit(messages, tools, **kwargs)

    monkeypatch.setattr(app.requests, "stream_chat", observed)
    first = CliRunner().invoke(cli, [
        "--profile", "terminal", "run", "--json", "--max-steps", "3", "--no-skills",
        "-w", str(root), "请先用 read 读取 id.txt，只调用这一次工具。最后只回复文件里的完整标记。",
    ])
    assert first.exit_code == 0
    events = [json.loads(line) for line in first.stdout.splitlines()]
    sid = events[-1]["session_id"]
    store = SessionStore(api_config.session_dir)
    saved = store.load(sid)
    assert saved.finished and marker in saved.messages[-1]["content"]
    assert [event["data"]["tool_name"] for event in events if event["kind"] == "tool_start"] == ["read"]
    assert any(m["role"] == "tool" and marker in m["content"] for m in saved.messages)
    config = replace(api_config.for_workspace(root), no_skills=True, max_steps=3, harness=read_profile("terminal"))
    session = AgentSession(config, session_id=sid)
    final = asyncio.run(session.submit("不要使用任何工具，只重复刚才的标记。"))
    assert final.session_id == sid and final.finished and marker in final.messages[-1]["content"]
    assert final.messages[:len(saved.messages)] == saved.messages
    assert final.tokens_in > saved.tokens_in and final.tokens_out > saved.tokens_out
    assert requests == [["read"]] * 3
    assert sorted(p.name for p in root.iterdir()) == ["id.txt"]
    assert (root / "id.txt").read_text() == marker
    refused = AgentSession(replace(config, harness=read_profile("unavailable")), session_id=sid)
    with pytest.raises(ValueError, match="model.openai"):
        asyncio.run(refused.submit("不能发送"))
    assert store.load(sid) == final and len(requests) == 3
    assert CliRunner().invoke(cli, ["--profile", "unavailable", "history", sid]).exit_code == 0


@pytest.mark.parametrize("entry", ["sdk", "rpc"])
async def test_live_serial_temporary_session(api_config, tmp_path, monkeypatch, entry):
    """同一进程内追问；SDK 句柄及 RPC 连接各持有自己的内存存储。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = tmp_path / "project"
    root.mkdir()
    marker = uuid4().hex
    (root / "id.txt").write_text(marker)
    profile = HarnessProfile("temporary", (
        ("loop", "builtin.loop.serial"), ("session_store", "builtin.session.memory"),
    ), preset="minimal")
    config = replace(api_config.for_workspace(root), no_skills=True, max_steps=3, harness=profile)
    if entry == "sdk":
        session = AgentSession(config)
        submit = session.submit
    else:
        output = io.BytesIO()
        server = RpcServer(config, stdout=output)
        server._writer = _Writer(output)

        async def submit(message):
            await server._dispatch({"id": 1, "type": "submit", "message": message})
            return await asyncio.wait_for(server._run.task, 90)

    first = await submit("只调用一次 read 读取 id.txt，回复该文件中的完整标记。")
    assert first.finished and marker in first.messages[-1]["content"]
    (root / "id.txt").unlink()
    second = await submit("不要使用任何工具，只重复刚才的标记。")
    assert second.finished and second.session_id == first.session_id
    assert marker in second.messages[-1]["content"] and second.tokens_in > first.tokens_in
    assert [c["function"]["name"] for m in second.messages for c in m.get("tool_calls", [])] == ["read"]
    assert not Path(config.session_dir).exists()
    if entry == "rpc":
        assert server.session_id == first.session_id
        assert config.api_key.encode() not in output.getvalue()
        assert [json.loads(line).get("kind") for line in output.getvalue().splitlines()].count("run_end") == 2
