import sys
from dataclasses import replace

import pytest

from coding_agent.host.config import Config
from coding_agent.host.shell.local_bash import linux_backend
from coding_agent.host.builder import AgentBuilder


def host(tmp_path, mode="default", approval="ask"):
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    return Config("test", "https://example.invalid", "test", workspace=str(root),
                  session_dir=str(tmp_path / "sessions"), discovery_tools=True,
                  permissions=mode, approval_policy=approval)


def test_invalid(tmp_path):
    with pytest.raises(ValueError):
        host(tmp_path, "FULL")
    with pytest.raises(ValueError):
        host(tmp_path, approval="yes")


@pytest.mark.parametrize("mode", ["default", "read-only", "workspace-write", "full-access"])
async def test_modes(tmp_path, mode):
    config = host(tmp_path, mode)
    outside = tmp_path / "outside"
    outside.write_text("hello")
    (tmp_path / "project/link").symlink_to(outside)
    runtime = await AgentBuilder.build(config)
    async with runtime.turn([]) as caps:
        tools = caps.registry
        full = mode == "full-access"
        for name, args in [("read", {"path": "link"}), ("ls", {"path": ".."}),
                           ("grep", {"path": "..", "pattern": "hello"}),
                           ("find", {"path": "..", "pattern": "outside"})]:
            assert (await tools.get(name).execute(**args)).ok == full
        if mode == "read-only":
            assert not set(tools.names()).intersection({"bash", "write", "edit"})
            return
        write = tools.get("write").execute
        assert not (await write(path="../outside", content="oops", workspace_root=str(tmp_path))).ok
        assert (await write(path="link", content="new")).ok == full
        assert (await tools.get("edit").execute(path="../outside", old_string="new", new_string="ok")).ok == full
        assert outside.read_text() == ("ok" if full else "hello")
    assert not (await write(path="after", content="oops")).ok


@pytest.mark.parametrize("mode", ["default", "workspace-write", "full-access"])
@pytest.mark.parametrize("approval", ["ask", "never"])
async def test_shell(tmp_path, mode, approval):
    runtime = await AgentBuilder.build(host(tmp_path, mode, approval))
    async with runtime.turn([]) as caps:
        bash = caps.registry.get("bash").execute
        assert not (await bash(command="echo mkfs")).ok
        result = await bash(command="echo rm")
        assert bool(result.meta.get("requires_approval")) == (approval == "ask")
        assert result.ok == (approval == "never" and mode == "full-access")
        if mode == "workspace-write":
            assert not (await bash(command="sh -c 'echo bad > ../escape'")).ok
            assert not (tmp_path / "escape").exists()
            assert (await bash(command='echo ok > "$TMPDIR/file"')).ok == (sys.platform == "darwin" or linux_backend() is not None)


@pytest.mark.parametrize("limit", [{"plan_mode": True}, {"read_only": True}, {"preset": "review"},
                                   {"preset": "minimal"}, {"permission_limit": "read-only"}])
async def test_limits(tmp_path, limit):
    runtime = await AgentBuilder.build(replace(host(tmp_path, "full-access", "never"), **limit))
    async with runtime.turn([], delegation=True) as caps:
        assert set(caps.registry.names()) <= {"read", "ls", "grep", "find"}
        assert not (await caps.registry.get("ls" if "ls" in caps.registry.names() else "read").execute(path="..")).ok


async def test_user_limit(tmp_path):
    runtime = await AgentBuilder.build(host(tmp_path, "full-access", "never"))
    async with runtime.turn([{"role": "user", "content": "只在项目内写入"}], delegation=True) as caps:
        assert "delegate_task" not in caps.registry.names()
        assert not (await caps.registry.get("write").execute(path="../x", content="bad")).ok
        bash = caps.registry.get("bash").execute
        assert not (await bash(command="echo rm")).ok
        assert not (await bash(command="echo bad > ../x", project_only=False)).ok


async def test_approval_cannot_change_policy(tmp_path, monkeypatch):
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app
    from coding_agent.host.session.approval import StaleApprovalError

    async def stream(*args, **kwargs):
        yield StreamEvent("tool_call", tool_call_id="a", tool_name="bash",
                          tool_args_raw='{"command":"echo rm > ../escaped"}')
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    config = host(tmp_path, "workspace-write")
    state = await app.run_task("test", config)
    sid = state.session_id
    assert state.stop_reason == "requires_approval"
    details = await app.approval_details(sid, config)
    assert details["approval_permissions"] == "workspace-write"
    for changed in (replace(config, permissions="full-access"), replace(config, approval_policy="never")):
        new = await app.approval_details(sid, changed)
        assert new["token"] != details["token"]
        with pytest.raises(StaleApprovalError):
            await app.decide_approval(sid, new["token"], "approve", changed)
    assert not (tmp_path / "escaped").exists()


async def test_sdk_rpc_fork(tmp_path, monkeypatch):
    import io
    import json
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app
    from coding_agent.plugins.entry.rpc.rpc import RpcServer, _Writer
    from coding_agent.host.session.store import SessionStore
    from coding_agent.sdk import AgentSession

    seen = []

    async def stream(*args, **kwargs):
        seen.append({t["function"]["name"] for t in args[1]})
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    config = host(tmp_path, "full-access")
    state = await AgentSession(config).submit("test")
    assert "bash" in seen[-1]
    store = SessionStore(config.session_dir)
    restricted = replace(config, permissions="read-only")
    for sid in [state.session_id, store.fork(state.session_id)]:
        await AgentSession(restricted, session_id=sid).submit("full-access")
        assert "bash" not in seen[-1]
    out = io.BytesIO()
    server = RpcServer(restricted, stdout=out)
    server._writer = _Writer(out)
    await server._handle_line(b'{"id":1,"type":"submit","message":"hello","permissions":"full-access"}\n')
    await server._run.task
    assert len(seen) == 4 and "bash" not in seen[-1]
    assert json.loads(out.getvalue().splitlines()[-1])["kind"] == "run_end"


async def test_chat_switch(tmp_path, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as chat
    from test_chat import script_input
    script_input(monkeypatch, "/permissions read-only", "/permissions full-access", "/permissions", "/exit")
    await chat.chat(host(tmp_path))
    output = capsys.readouterr().out
    assert output.count("权限 read-only") == 2
    assert "交互终端" in output


@pytest.mark.parametrize("answer", ["YES", "no"])
async def test_chat_confirmation(tmp_path, monkeypatch, capsys, answer):
    from coding_agent.plugins.entry import terminal as chat
    from test_chat import script_input

    monkeypatch.setattr(chat.console, "_force_terminal", True)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    script_input(monkeypatch, "/permissions full-access never", answer, "!! echo rm > marker", "/exit")
    await chat.chat(host(tmp_path))
    assert (tmp_path / "project/marker").exists() == (answer == "YES")


def test_cli_json_project_cannot_elevate(tmp_path, monkeypatch):
    import json
    from typer.testing import CliRunner
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app
    from coding_agent.host.main import app as cli
    from test_session_cli import environment

    environment(monkeypatch, tmp_path)
    settings = tmp_path / ".coding-agent/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"permissions":"full-access","approval_policy":"never"}')
    observed = []

    async def stream(messages, schemas, **kwargs):
        observed.append({t["function"]["name"] for t in schemas})
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    result = CliRunner().invoke(cli, ["run", "test", "--json", "--permissions", "read-only",
                                      "--approval-policy", "never", "--trust-project"])
    assert result.exit_code == 0, result.output
    assert "bash" not in observed[0]
    assert json.loads(result.stdout.splitlines()[-1])["kind"] == "run_end"


async def test_unavailable_sandbox(tmp_path, monkeypatch):
    from coding_agent.host.shell import local_bash
    runtime = await AgentBuilder.build(host(tmp_path, "workspace-write"))
    async with runtime.turn([]) as caps:
        monkeypatch.setattr(local_bash, "linux_backend", lambda: None)
        monkeypatch.setattr(local_bash.sys, "platform", "linux")
        result = await caps.registry.get("bash").execute(command="echo no > blocked")
        assert not result.ok and not (tmp_path / "project/blocked").exists()


async def test_default_registry_rejects_host_arguments(tmp_path):
    from coding_agent.host.tool_registry import build_default_registry
    registry = build_default_registry(str(tmp_path))
    assert not (await registry.get("read").execute(path="../x", full_access=True)).ok
    assert not (await registry.get("bash").execute(command="echo rm", approval_policy="never",
                                                   permissions="full-access")).ok


def test_resume_does_not_restore_full_access(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app
    from coding_agent.host.main import app as cli
    from coding_agent.host.session.store import SessionStore
    from test_session_cli import environment

    environment(monkeypatch, tmp_path)
    project = tmp_path / "repo"
    project.mkdir()
    calls = []

    async def stream(messages, schemas, **kwargs):
        calls.append({schema["function"]["name"] for schema in schemas})
        if len(calls) == 1:
            yield StreamEvent("tool_call", tool_call_id="outside", tool_name="write",
                              tool_args_raw='{"path":"../first","content":"ok"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="finished")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    runner = CliRunner()
    result = runner.invoke(cli, ["run", "task", "--workspace", str(project), "--max-steps", "1",
                                 "--permissions", "full-access", "--json"])
    assert result.exit_code == 1 and (tmp_path / "first").read_text() == "ok"
    [sid] = SessionStore(tmp_path / "sessions").list_sessions()
    result = runner.invoke(cli, ["resume", sid, "--permissions", "read-only", "--json"])
    assert result.exit_code == 0, result.output
    assert "write" in calls[0] and "write" not in calls[1]


async def test_approved_command_stays_confined(tmp_path, monkeypatch):
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app

    async def stream(messages, schemas, **kwargs):
        if messages[-1]["role"] == "tool":
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")
        else:
            yield StreamEvent("tool_call", tool_call_id="ask", tool_name="bash",
                              tool_args_raw='{"command":"echo rm > inside && echo rm > ../escaped"}')
            yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    config = host(tmp_path, "workspace-write")
    state = await app.run_task("test", config)
    details = await app.approval_details(state.session_id, config)
    result = await app.decide_approval(state.session_id, details["token"], "approve", config)
    assert result.finished
    assert (tmp_path / "project/inside").exists() == (sys.platform == "darwin" or linux_backend() is not None)
    assert not (tmp_path / "escaped").exists()
