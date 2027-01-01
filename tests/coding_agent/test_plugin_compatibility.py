"""从 a909d2b 的独立副本取得对照值。只替换环境段的机器相关文本。"""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

from coding_agent.host.commands import dispatch
from coding_agent.host.config import Config
from coding_agent.core.builtin_commands import visible_commands
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host.session.session_scope import current_session
from coding_agent.host.builder import AgentBuilder


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    project = tmp_path / "project"
    project.mkdir()
    (project / ".git").mkdir()
    return Config("unused", "http://127.0.0.1:1", "offline", workspace=str(project),
                  session_dir=str(tmp_path / "sessions"), security_audit=True)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


_WITH_TODO = ("builtin.filesystem", "builtin.search", "builtin.todo")


@pytest.mark.parametrize("options, names, binding, schemas, sections", [
    pytest.param(
        {}, "read edit bash write",
        "8114dd2b42a63008474802bed396e3e6725632c8294706c05791fcd0d94614cf",
        "1311be7e3c28e82f5d30e4b526d8cc5ca6eeda09fc666e7ce61acefea1e929b0",
        "a1008b0e319434a053406d6616db026cac8898ee5b0efe52e0ca7fdd6f185d4a",
        id="default"),
    pytest.param(
        dict(enabled_plugins=_WITH_TODO, discovery_tools=True), "read edit write grep find todo ls",
        "b2ccab24bcb3cbb01c752bc344294bd1d9e1e82b21ce3636593672aaca0a735e",
        "8612b72915d8205a674f58f717b273634696b9d585699e7335138709d6ebfc89",
        "6044fdcc52922663b7606f196524d2e5f836cac585790cde50bfde90cc7c4198",
        id="enabled"),
    pytest.param(
        dict(enabled_plugins=_WITH_TODO, discovery_tools=True, disabled_plugins=("builtin.todo",)),
        "read edit write grep find ls",
        "b44372964b79648f5348346e165c8f956b09a626c781a422ab50436edba3fb0c",
        "a8506f7201642ff9d2e6436a9e977ace99c84350310937793a6a9eb44d04b3dd",
        "3e0b0c7d9de621f9e84a7564bca1ed3bfce2eec1e8d00e05d241cbbcaebf73dd",
        id="disabled"),
])
async def test_published_plugin_contract(host, options, names, binding, schemas, sections):
    runtime = await AgentBuilder.build(replace(host, **options))
    assert runtime.config.preset_digest == binding
    help_text = visible_commands(runtime.config).get("/todo")
    async with runtime.turn([], activate=False, discover_mcp=False) as caps:
        assert caps.registry.names() == names.split()
        assert fingerprint(caps.registry.schemas()) == schemas
        assert fingerprint([
            asdict(replace(s, text="<environment>") if s.name == "environment" else s)
            for s in caps.preview.sections
        ]) == sections
        if "todo" in names.split():
            assert caps.tool_info["todo"].source == "builtin.todo"
            assert help_text == "查看当前会话待办"
        else:
            assert help_text is None and "todo" not in caps.tool_info


@pytest.mark.parametrize("temporary", [False, True])
async def test_legacy_task_key_and_audit(host, temporary):
    """独立构造旧版数据，避免键编码或项顺序同时改变时读写互测误通过。"""
    config = replace(host, enabled_plugins=_WITH_TODO)
    store = (MemorySessionStore if temporary else SessionStore)(config.session_dir)
    sid = store.new_session("check", workspace=config.workspace)
    key = fingerprint(["builtin.todo", "builtin", "session", str(Path(config.workspace).resolve()),
                       str(store.root), sid, "tasks"])
    data = json.dumps([{"task": "核对", "status": "pending"}]).encode()
    directory = Path.home() / ".coding-agent/storage/builtin.todo"
    if temporary:
        with store.claim(sid):
            current_session()[2][key] = data
    else:
        directory.mkdir(parents=True)
        (directory / f"{key}.json").write_bytes(data)
        store = SessionStore(config.session_dir)
    assert dispatch("/todo", [], config, store, sid)[1] == "[pending] 核对"
    await Security(store, sid, config).record("tool", "todo", "proposed")
    event, = security_report(store, sid)["events"]
    assert event["source"] == "todo"
    if temporary:
        assert not directory.exists() and not store.root.exists()
    else:
        assert (directory / f"{key}.json").read_bytes() == data
