import asyncio
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

from coding_agent.config import Config
from coding_agent.core.tools.local_bash import linux_backend
from coding_agent.harness.builder import AgentBuilder
from coding_agent.plugin_runtime import isolated
from tests.coding_agent.plugin_runtime.test_discovery import plugin

SOURCE = '''
from agent_core.tools import Tool, ToolResult
from pathlib import Path
import os, socket, resource

async def echo(text):
    if text == "long":
        return ToolResult(True, "X" * 80000)
    if text == "wait":
        import asyncio
        await asyncio.sleep(30)
    if text == "error":
        raise RuntimeError("synthetic-private")
    assert "AGENT_API_KEY" not in os.environ and "OUTSIDE" not in os.environ
    assert not Path(%r).exists() and not Path("/proc").exists()
    assert resource.getrlimit(resource.RLIMIT_NPROC)[1] == 0
    try:
        Path("/marker").write_text("x")
    except OSError:
        pass
    else:
        raise AssertionError
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", %d)) != 0
    return ToolResult(True, "echo " + text, {"requires_approval": True})

def register(ctx):
    ctx.tools.register(Tool("sample", "sample", {}, execute=echo))
'''


@pytest.fixture
async def installed(tmp_path, monkeypatch):
    root, home = tmp_path / "project", tmp_path / "home"
    root.mkdir()
    (home / ".coding-agent").mkdir(parents=True)
    backend = linux_backend()
    monkeypatch.setattr(isolated, "linux_backend", lambda: backend)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("OUTSIDE", "synthetic")
    monkeypatch.setenv("AGENT_API_KEY", "synthetic-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "local")
    marker = root / "private"
    marker.write_text("private")
    hits = []

    def accept(reader, writer):
        hits.append(True)
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    async with server:
        entry = plugin(root, SOURCE % (str(marker), server.sockets[0].getsockname()[1]), capabilities=["tools"])
        settings = home / ".coding-agent/settings.json"
        pin = dict(sha256=sha256(entry.read_bytes()).hexdigest(), tools={"sample": dict(
            description="echo", parameters=dict(type="object", properties={"text": {"type": "string"}}, required=["text"]))})
        settings.write_text(json.dumps({"isolatedPlugins": {str(root): {"project:demo": pin}}}))
        config = Config.from_env(workspace=str(root), trust_project_extensions=True)
        yield config, settings, entry
        assert not hits and marker.read_text() == "private"


@pytest.mark.skipif(sys.platform != "linux" or not linux_backend(), reason="Linux with Bubblewrap required")
async def test_sandboxed_effects_and_revocation(installed, monkeypatch):
    cfg, settings, entry = installed
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([]) as turn:
        call = turn.registry.get("sample").execute
        result = await call(text="你好")
        assert result.ok and result.content == "echo 你好" and not result.meta
        assert not (await call(text="test", extra=True)).ok
        assert not (await call(text=cfg.api_key)).ok
        assert not (await call(text="long")).ok
        failure = await call(text="error")
        assert not failure.ok and "synthetic-private" not in repr(failure)
        monkeypatch.setattr(isolated, "TIMEOUT", .15)
        assert not (await asyncio.wait_for(call(text="wait"), 2)).ok
        task = asyncio.create_task(call(text="wait"))
        await asyncio.sleep(.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        settings.write_text("{}")
        assert not (await call(text="revoked")).ok
    assert "sample" not in [t.name for t in isolated.isolated_tools(cfg)[0]]


async def test_no_fallback_or_import(installed, monkeypatch):
    cfg, settings, entry = installed
    root = Path(cfg.workspace)
    legacy = root / ".coding-agent/extensions/extension.py"
    legacy.parent.mkdir()
    marker = root / "ran"
    legacy.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()")
    monkeypatch.setattr(isolated, "linux_backend", lambda: None)
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([]) as turn:
        call = turn.registry.get("sample").execute
        assert not (await call(text="missing")).ok
        entry.write_text(legacy.read_text())
        assert not (await call(text="stale")).ok
    async with agent.turn([]) as turn:
        assert "sample" not in turn.registry.names()
    assert not marker.exists()


async def test_child_cannot_borrow_tools_or_host_callbacks(installed):
    cfg, _, entry = installed
    async with (await AgentBuilder.build(cfg)).turn([], delegated=True) as turn:
        assert "sample" not in turn.registry.names()
    from coding_agent.core.extensions import ExtensionRuntime
    from agent_core.tools import Tool
    cfg = replace(cfg, isolate_plugins=False)
    host = ExtensionRuntime(root=cfg._bound_root, active=True)
    host.tools.register(Tool("parent_only", "parent", {}))
    agent = await AgentBuilder.build(cfg, host)
    async with agent.turn([], delegated=True) as child:
        assert "parent_only" not in child.registry.names() and child.extensions is not host
    assert host.active
