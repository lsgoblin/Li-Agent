"""Offline boundary tests. All markers, services and workspaces are disposable."""

import asyncio
import os
from pathlib import Path
import sys

import pytest

from coding_agent.host.config import Config
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.host.safety import Decision, SafetyPolicy
from coding_agent.host.session.store import SessionStore
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.plugins.shell import bash
from coding_agent.host.shell import local_bash
from coding_agent.host import file_access
from coding_agent.host.shell.bash_options import BashOptions
from test_approval import paused


def test_workspace_identity(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    config = Config("synthetic", "https://example.invalid", "test", workspace=str(root))
    root.rename(tmp_path / "old")
    root.mkdir()
    with pytest.raises(ValueError, match="工作区"):
        config.check_workspace_binding()


@pytest.mark.parametrize("name", [".env", "sub/.env.local", ".git/config", ".coding-agent/settings.json",
                                  "sub/private.pem", ".ssh/id_rsa"])
async def test_protected_resources(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("synthetic-marker")
    (tmp_path / "alias").symlink_to(path)
    tools = build_default_registry(str(tmp_path), discovery_tools=True)
    for target in [name, "alias"]:
        for tool, args in [("read", {}), ("write", {"content": "bad"}),
                           ("edit", {"old_string": "synthetic", "new_string": "bad"}),
                           ("grep", {"pattern": "marker"})]:
            result = await tools.get(tool).execute(path=target, **args)
            assert not result.ok and "synthetic-marker" not in result.content
    assert path.read_text() == "synthetic-marker"


async def test_recursive_grep(tmp_path):
    import shutil
    if not shutil.which("rg"):
        pytest.skip("requires rg")
    (tmp_path / ".env").write_text("marker-secret")
    (tmp_path / "ordinary").write_text("marker-public")
    grep = build_default_registry(str(tmp_path), discovery_tools=True).get("grep")
    result = await grep.execute(pattern="marker")
    assert result.ok and "marker-public" in result.content and "marker-secret" not in result.content


@pytest.mark.skipif(sys.platform != "linux", reason="Linux directory descriptors")
async def test_parent_redirect_during_write(tmp_path, monkeypatch):
    from contextlib import contextmanager
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "file").write_text("unchanged")
    original = file_access.staged_write

    @contextmanager
    def swap(*args):
        with original(*args) as temp:
            root.rename(tmp_path / "old")
            root.symlink_to(outside)
            yield temp

    monkeypatch.setattr(file_access, "staged_write", swap)
    tool = build_default_registry(str(root)).get("write")
    assert not (await tool.execute(path="file", content="bad")).ok
    assert (outside / "file").read_text() == "unchanged"
    assert not list((tmp_path / "old").iterdir())


@pytest.mark.parametrize("command", ["npm --silent i example", "npm ci", "python -m pip install example"])
def test_installs_pause(command):
    assert SafetyPolicy(".").check_command(command) is Decision.ASK


async def test_no_dispatch(tmp_path):
    calls = []

    async def backend(*args, **kwargs):
        calls.append(args)

    opts = BashOptions(operations=backend)
    for kw in [{"permissions": "unknown"}, {"approval_policy": "unknown"}, {"permissions": "read-only"}]:
        assert not (await bash.execute("echo hello", workspace_root=str(tmp_path), options=opts, **kw)).ok
    for command in ["git push -f", "rm -r -f -- /", "echo ok && git push --force"]:
        assert SafetyPolicy(".").check_command(command) is Decision.DENY
        result = await bash.execute("echo ok", workspace_root=str(tmp_path),
                                    options=BashOptions(operations=backend, command_prefix=command))
        assert result.meta["decision"] == "deny"
    assert not calls


def test_expired_approval_cannot_start(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid = paused(store, tmp_path)
    shell = str(local_bash.resolve_bash(None))
    request = store.approval(sid, shell)
    os.utime(store._path(sid), (1, 1))
    with store.claim(sid):
        with pytest.raises(StaleApprovalError, match="过期"):
            store.choose_approval(sid, request["token"], shell, "approve")
        assert not store.pending(sid)
        store.choose_approval(sid, request["token"], shell, "reject")
    assert not (tmp_path / "approved.txt").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux backend")
async def test_missing_backend(tmp_path, monkeypatch):
    monkeypatch.setattr(local_bash, "linux_backend", lambda: None)
    result = await bash.execute("touch started", workspace_root=str(tmp_path), project_only=True)
    assert not result.ok and not (tmp_path / "started").exists()


@pytest.mark.skipif(not local_bash.linux_backend(), reason="requires Linux bubblewrap")
async def test_linux_descendant_isolation(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("untouched")
    hits = []

    def accept(reader, writer):
        hits.append(1)
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        command = f"""bash -c 'echo ok > inside; echo tmp > "$TMPDIR/private"; echo bad > {outside};
        test ! -e {outside} && ! echo bad > /dev/tcp/127.0.0.1/{port}'"""
        result = await bash.execute(command, workspace_root=str(root), permissions="workspace-write", timeout=5)
        assert result.ok, result.content
        assert (root / "inside").read_text() == "ok\n"
        assert not (root / "private").exists()
        assert outside.read_text() == "untouched" and not hits


def test_mcp_identity_changes_before_launch(tmp_path):
    from coding_agent.plugins.mcp.policy import ID, servers, authorized

    script = tmp_path / "server.py"
    script.write_text("raise RuntimeError")
    grant = {"enabled": True, "command": sys.executable, "args": [str(script)], "allowed_tools": ["lookup"]}
    config = Config("synthetic", "https://example.invalid", "test", workspace=str(tmp_path),
                    plugin_config={ID: {"enabled": True, "servers": {"local": grant}}})
    server = servers(config)[0]["local"]
    assert authorized(config, server)
    script.rename(tmp_path / "old")
    script.write_text("raise SystemExit")
    assert not authorized(config, server)


def test_private_session_creation_and_redirect(tmp_path):
    store = SessionStore(tmp_path)
    sid = store.new_session("synthetic")
    path = store._path(sid)
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    original = path.rename(tmp_path / "old")
    path.symlink_to(original)
    with pytest.raises(ValueError):
        store.load(sid)


def test_export_encodings_and_terminal():
    from base64 import b64encode
    from urllib.parse import quote
    from coding_agent.host.session.export import redact
    from coding_agent.host.console.render import terminal_text
    from coding_agent.host.console.transcript import safe_text

    secret = "synthetic+A /B"
    for value in (secret, quote(secret, safe=""), b64encode(secret.encode()).decode()):
        assert redact(value, (secret,)) == "[REDACTED]"
    for render in (safe_text, terminal_text):
        text = render("中文\n\x1b]title\x07\u202eabc\u2069")
        assert text.startswith("中文\n")
        assert not set("\x1b\x07\u202e\u2069").intersection(text)


async def test_budget_reaps_late_writer(tmp_path):
    options = BashOptions(max_output_bytes=64)
    result = await bash.execute("printf '%0500d' 1; sleep .4; touch late", workspace_root=str(tmp_path),
                                options=options, timeout=3)
    assert not result.ok and "字节限制" in result.content
    await asyncio.sleep(.5)
    assert not (tmp_path / "late").exists()


def test_wheel_replaced_between_inspection_and_extract(tmp_path, monkeypatch):
    from coding_agent.host import packages
    from test_packages import make_wheel

    monkeypatch.setenv("HOME", str(tmp_path))
    wheel = make_wheel(tmp_path, prompts={"sample": "original"})
    original = packages._extract

    def changed(meta, path, destination):
        make_wheel(tmp_path, prompts={"sample": "modified"})
        original(meta, path, destination)

    monkeypatch.setattr(packages, "_extract", changed)
    with pytest.raises(packages.PackageError, match="已变化"):
        packages.install(wheel)
    assert not packages.list_packages()


async def test_stdio_frame_limits(tmp_path):
    import io
    import json
    from coding_agent.plugins.entry.rpc.rpc import MAX_REQUEST, RpcServer

    payload = b"X" * (MAX_REQUEST + 5) + b'\n' + b'[' * 3000 + b'\n{"type":"status"}\n'
    out = io.BytesIO()
    config = Config("synthetic", "https://example.invalid", "test", workspace=str(tmp_path))
    server = RpcServer(config, stdin=io.BytesIO(payload), stdout=out)
    await server.serve()
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [frame["success"] for frame in frames] == [False, False, True]
    assert b"XXX" not in out.getvalue()


async def test_prepared_call_is_single_use(tmp_path):
    from coding_agent.host.builder import AgentBuilder

    config = Config("synthetic", "https://example.invalid", "test", workspace=str(tmp_path))
    runtime = await AgentBuilder.build(config)
    async with runtime.turn([]) as caps:
        write = caps.registry.get("write").execute
        action = await caps.scope.prepare(write, {"path": "once", "content": "new"})
        results = await asyncio.gather(action(), action())
        assert sum(r.ok for r in results) == 1
        assert (tmp_path / "once").read_text() == "new"


async def test_stop_marker_revokes_prepared_operation(tmp_path, monkeypatch, caplog):
    from coding_agent.host.builder import AgentBuilder

    monkeypatch.setenv("HOME", str(tmp_path))
    marker = tmp_path / ".coding-agent/STOP"
    marker.parent.mkdir()
    config = Config("synthetic", "https://example.invalid", "test", workspace=str(tmp_path))
    runtime = await AgentBuilder.build(config)
    with caplog.at_level("INFO", logger="coding_agent.plugins"):
        async with runtime.turn([]) as caps:
            write = caps.registry.get("write").execute
            action = await caps.scope.prepare(write, {"path": "blocked", "content": "private-content"})
            marker.touch()
            assert not (await action()).ok
            assert not (await write(path="blocked", content="private-content")).ok
    assert "phase=revoked" in caplog.text and "phase=denied" in caplog.text
    assert "private-content" not in caplog.text and not (tmp_path / "blocked").exists()


@pytest.mark.skipif(not local_bash.linux_backend(), reason="requires Linux bubblewrap")
async def test_linux_timeout_kills_descendants(tmp_path):
    command = "bash -c 'touch started; sleep .8; touch late' & wait"
    result = await bash.execute(command, workspace_root=str(tmp_path), permissions="workspace-write", timeout=.35)
    assert not result.ok and result.meta["timed_out"] and (tmp_path / "started").exists()
    await asyncio.sleep(.85)
    assert not (tmp_path / "late").exists()
