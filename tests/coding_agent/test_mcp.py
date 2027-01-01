"""Harness integration with an actual local stdio process; no model or external service."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import approvals, runtime as app
from coding_agent.host.session.store import SessionStore, UncertainSessionError
from coding_agent.plugins.mcp.policy import ID, servers
from coding_agent.plugins.mcp import client
from coding_agent.plugins.mcp.tools import _content
from coding_agent.host.builder import AgentBuilder
from tests.coding_agent.harness.test_presets import host
from tests.coding_agent.test_plugin_commands import script


def server(**options):
    return {"enabled": True, "command": sys.executable,
            "args": ["-I", str(Path(__file__).with_name("mcp_fixture.py")), str(Path.cwd() / "events")],
            "allowed_tools": ["lookup"], **options}


def configured(host, **entries):
    return replace(host, plugin_config={ID: {"enabled": True, "servers": entries}})


def events():
    return Path("events").read_text().splitlines() if Path("events").exists() else []


def sdk():
    pytest.importorskip("mcp")
    pytest.importorskip("jsonschema")


async def pause(config, monkeypatch, tool="lookup", args=None, service="demo"):
    name = f"mcp__{service}__{tool}"
    original = app.requests.stream_chat

    async def stream(messages, tools, **kwargs):
        assert name in [item["function"]["name"] for item in tools]
        yield StreamEvent("tool_call", tool_name=name, tool_call_id="call1", tool_args_raw=json.dumps(args or {}))
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("fixture", config)
    monkeypatch.setattr(app.requests, "stream_chat", original)
    assert state.stop_reason == "requires_approval"
    request = await app.approval_details(state.session_id, config)
    return state.session_id, request["token"]


async def test_sdk_stdio_discovery_and_call(host, capfd, monkeypatch):
    sdk()
    agent = await AgentBuilder.build(configured(host, demo=server(max_calls=1)))
    name = "mcp__demo__lookup"
    async with agent.turn([]) as caps:
        assert name in caps.registry.names(), caps.diagnostics
        assert "mcp__demo__unknown" not in caps.registry.names()
        assert caps.tool_info[name].source == ID
        assert "INJECT_DESCRIPTION" not in caps.prompt[0]
        tool = caps.registry.get(name)
        assert not tool.parallel_safe and tool.parameters["required"] == ["number"]
        for kwargs in ({}, {"number": True}, {"number": 1, "extra": 2}):
            assert not (await tool.execute(**kwargs)).ok
        assert (await tool.execute(number=42)).meta["requires_approval"]
    assert not (await tool.execute(number=42)).ok
    assert events()[1:] == ["stop"]
    config = configured(host, demo=server(max_calls=1))
    sid, token = await pause(config, monkeypatch, args={"number": 42})
    config = replace(config, security_audit=True)
    emitted = []
    state = await app.decide_approval(sid, token, "approve", config, on_event=emitted.append)
    result, = [e.data["result"] for e in emitted if e.kind == "tool_end"]
    assert state.finished and result.ok and result.meta["untrusted"] and "INJECT_RESULT" in result.content
    assert json.loads(result.content.split("> ", 1)[1].splitlines()[0])["has_key"] is False
    assert events().count("lookup 42") == 1 and events()[-1] == "stop"
    from coding_agent.host.security import security_report
    audit = security_report(SessionStore(config.session_dir), sid)["events"]
    assert [e["phase"] for e in audit if e["source"] == "mcp"] == ["dispatch", "success"]
    assert "private test stderr" not in capfd.readouterr().err


async def test_chat_inventory_and_explicit_probe(host, monkeypatch, capsys):
    sdk()
    config = configured(host, demo=server())
    text = await script(config, monkeypatch, capsys, "/mcp", "/tools", "/plugins doctor")
    assert "授权工具 lookup" in text and not events()
    text = await script(config, monkeypatch, capsys, "/mcp tools")
    assert "mcp__demo__lookup" in text
    assert len(events()) == 2 and events()[-1] == "stop"


async def test_disabled_project_only_and_inspection_never_connect(host, monkeypatch):
    settings = {"enabled": True, "servers": {"demo": server()}}
    Path(".coding-agent/settings.json").write_text(json.dumps({
        "mcpProjects": {str(host._bound_root): settings}, "plugin_config": {ID: settings}}))
    config = configured(host, demo=server())
    monkeypatch.setattr(client, "_sdk", lambda: pytest.fail("unexpected SDK import"))
    for item in (host, replace(host, preset_plugin_config={ID: settings}),
                 replace(config, read_only=True), replace(config, permissions="workspace-write"),
                 replace(config, plan_mode=True), replace(config, disabled_plugins=(ID,)),
                 replace(config, allowed_tools=("read",)), replace(config, preset="minimal"),
                 configured(host, demo=server(enabled=False))):
        agent = await AgentBuilder.build(item)
        async with agent.turn([]) as caps:
            assert not any(x.startswith("mcp__") for x in caps.registry.names())
    agent = await AgentBuilder.build(config)
    for messages, flags in [([], {"activate": False}), ([], {"delegated": True}),
                            ([{"role": "user", "content": "只在项目内写文件"}], {})]:
        async with agent.turn(messages, **flags) as caps:
            assert "mcp__demo__lookup" not in caps.registry.names()
    assert not events()


@pytest.mark.parametrize("options", [
    {"command": "python"}, {"args": "arbitrary"}, {"allowed_tools": []}, {"allowed_tools": ["*"]},
    {"allowed_tools": ["lookup", "lookup"]}, {"type": "streamable-http"}, {"timeout": True}, {"env": {}},
])
def test_reject_malformed_config(host, options):
    active, issues = servers(configured(host, bad=server(**options)))
    assert not active and issues


async def test_missing_sdk_does_not_block_other_tools(host, monkeypatch):
    def missing():
        raise ImportError("private sdk path")
    monkeypatch.setattr(client, "_sdk", missing)
    agent = await AgentBuilder.build(configured(host, demo=server()))
    async with agent.turn([]) as caps:
        assert "read" in caps.registry.names() and "mcp__demo__lookup" not in caps.registry.names()
        assert "uv sync --extra mcp" in str(caps.diagnostics) and "private sdk path" not in str(caps.diagnostics)


async def test_pagination_and_duplicate_names():
    class Pages:
        async def list_tools(self, *, cursor):
            return SimpleNamespace(tools=[SimpleNamespace(name=cursor or "first")],
                                   next_cursor=None if cursor else self.next_page)
    pages = Pages()
    pages.next_page = "second"
    assert list(await client._list(pages, ["second"])) == ["second"]
    pages.next_page = "first"
    with pytest.raises(ValueError):
        await client._list(pages, ["first"])


async def test_multiserver_revocation_and_budget(host, monkeypatch):
    sdk()
    path = Path.home() / ".coding-agent/settings.json"
    values = {"demo": server(max_bytes=12), "other": server(allowed_tools=["lookup", "fail"]),
              "missing": server(command=str(Path.cwd() / "nonexistent"))}
    path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): {"enabled": True, "servers": values}}}))
    agent = await AgentBuilder.build(host)
    async with agent.turn([]) as caps:
        assert "missing" in str(caps.diagnostics)
        assert caps.prompt[0].count(client.GUIDANCE) == 1
        assert (await caps.registry.get("mcp__demo__lookup").execute(number=5)).meta["requires_approval"]
        assert (await caps.registry.get("mcp__other__lookup").execute(number=7)).meta["requires_approval"]
        assert not [e for e in events() if e.startswith("lookup")]
    for service, key, args in [("demo", "lookup", {"number": 5}), ("other", "lookup", {"number": 7}),
                               ("other", "fail", {})]:
        sid, token = await pause(host, monkeypatch, key, args, service)
        emitted = []
        await app.decide_approval(sid, token, "approve", host, on_event=emitted.append)
        result, = [e.data["result"] for e in emitted if e.kind == "tool_end"]
        if service == "demo":
            assert result.ok and result.meta["truncated"] and result.meta["payload_bytes"] <= 12
        if key == "fail":
            assert not result.ok and "sk-fakeSecret" not in result.content
    async with agent.turn([]) as caps:
        values["other"]["args"].append("changed")
        path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): {"enabled": True, "servers": values}}}))
        assert not (await caps.registry.get("mcp__other__lookup").execute(number=8)).ok
        path.write_text("{}")
        assert not (await caps.registry.get("mcp__demo__lookup").execute(number=9)).ok
    assert [e for e in events() if e.startswith("lookup")] == ["lookup 5", "lookup 7"]
    assert events().count("stop") == sum(e.startswith("start ") for e in events())


@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupt_and_timeout_never_replay(host, cancel, monkeypatch):
    sdk()
    config = configured(host, demo=server(allowed_tools=["slow"], timeout=3))
    sid, token = await pause(config, monkeypatch, "slow")
    store = SessionStore(config.session_dir)
    task = asyncio.create_task(app.decide_approval(sid, token, "approve", config))
    if cancel:
        async with asyncio.timeout(5):
            while "slow" not in events():
                await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(UncertainSessionError, match="超时"):
            await task
    with store.claim(sid):
        assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"
    with pytest.raises(UncertainSessionError):
        await app.decide_approval(sid, token, "approve", config)
    with pytest.raises(UncertainSessionError):
        await app.resume_task(sid, config)
    assert events().count("slow") == 1 and events()[-1] == "stop"


async def test_main_loop_pairs_mcp_call_with_history(host, monkeypatch):
    """The model events exercise wiring only. The subprocess and session log are real."""
    sdk()
    config = configured(host, demo=server())
    name, requests, emitted = "mcp__demo__lookup", [], []

    async def stream(messages, tools, **kwargs):
        requests.append(messages)
        assert name in [item["function"]["name"] for item in tools]
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_name=name, tool_call_id="lookup-1", tool_args_raw='{"number": 29}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect ticket 29", config, on_event=emitted.append)
    assert state.stop_reason == "requires_approval" and len(requests) == 1
    assert events()[1:] == ["stop"]
    details = await app.approval_details(state.session_id, config)
    state = await app.decide_approval(state.session_id, details["token"], "approve", config, on_event=emitted.append)
    assert state.finished and len(requests) == 2
    assert not any("approval_binding" in m for m in requests[-1])
    assert "INJECT_RESULT" not in requests[-1][0]["content"]
    assert [e.data["tool_name"] for e in emitted if e.kind == "tool_end"] == [name, name]
    saved = SessionStore(host.session_dir).load(state.session_id)
    result, = (m for m in saved.messages if m.get("tool_call_id", "").startswith("approved_"))
    assert result["role"] == "tool" and "INJECT_RESULT" in result["content"]
    assert events().count("lookup 29") == 1 and events()[-1] == "stop"


async def test_discovery_timeout_reaps_process(host):
    sdk()
    options = server(args=["-I", "-c", "import os,time;print(os.getpid(),file=open('proc','w'));time.sleep(60)"],
                     timeout=1)
    agent = await AgentBuilder.build(configured(host, hung=options))
    async with asyncio.timeout(12), agent.turn([]) as caps:
        assert "hung" in str(caps.diagnostics) and "read" in caps.registry.names()
    if sys.platform != "win32":
        import os
        pid = int((Path.home() / "proc").read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_text_and_structured_content_share_budget():
    response = SimpleNamespace(content=[SimpleNamespace(type="text", text='{"ticket":42}')],
                               structured_content={"ticket": 42})
    assert json.loads(_content(response, ())) == {"ticket": 42}
    response.content[0].text = "note"
    assert _content(response, ()).splitlines() == ["note", '{"ticket": 42}']
    response.structured_content = {"result": "note"}
    assert _content(response, ()) == "note"


async def test_cancel_during_start_skips_later_servers(host):
    sdk()
    options = server(args=["-I", "-c", "import os,time;print(os.getpid(),file=open('proc','w'));time.sleep(60)"])
    agent = await AgentBuilder.build(configured(host, first=options, second=server()))

    async def start():
        async with agent.turn([]):
            pytest.fail("unexpected completed discovery")

    path = Path.home() / "proc"
    async with asyncio.timeout(12):
        task = asyncio.create_task(start())
        while not path.exists() or not path.read_text():
            await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not events()
    if sys.platform != "win32":
        import os
        with pytest.raises(ProcessLookupError):
            os.kill(int(path.read_text()), 0)


async def test_cancel_reject_and_resume_no_business_calls(host, monkeypatch):
    sdk()
    config = configured(host, demo=server())
    sid, token = await pause(config, monkeypatch, args={"number": 12})
    before = events()
    store = SessionStore(config.session_dir)
    state = store.load(sid)
    assert await app.resume_task(sid, config, offer_approval=True) == state
    with pytest.raises(ValueError, match="requires_approval"):
        await app.resume_task(sid, config)
    monkeypatch.setattr(approvals, "resolve_bash", lambda *_: pytest.fail("unexpected Bash dependency"))
    assert await app.decide_approval(sid, token, "cancel", config) == state
    assert (await app.approval_details(sid, config))["token"] == token
    assert events() == before
    result = await app.decide_approval(sid, token, "reject", config)
    assert result.finished and "用户拒绝执行 mcp__demo__lookup" in result.messages[-2]["content"]
    assert not any(e.startswith("lookup") for e in events())


async def test_stale_target_and_permission_never_dispatch(host, monkeypatch):
    sdk()
    config = configured(host, demo=server())
    sid, token = await pause(config, monkeypatch, args={"number": 3})
    before = events()
    for new in [replace(config, approval_policy="never"), replace(config, read_only=True),
                replace(config, permissions="workspace-write"), replace(config, allowed_tools=("read",)),
                configured(host, demo=server(allowed_tools=["fail"])), configured(host, demo=server(timeout=9)),
                configured(host, demo=server(enabled=False)), host]:
        with pytest.raises(ValueError):
            await app.decide_approval(sid, token, "approve", new)
    with pytest.raises(ValueError):
        await app.decide_approval(sid, "0" * 64, "approve", config)
    store = SessionStore(config.session_dir)
    path = store.root / f"{sid}.jsonl"
    data = path.read_text()
    changed = data.replace(r'\"number\": 3', r'\"number\": 4')
    assert changed != data
    path.write_text(changed)
    new_token = (await app.approval_details(sid, config))["token"]
    assert token != new_token
    for value in [token, new_token]:
        with pytest.raises(ValueError):
            await app.decide_approval(sid, value, "approve", config)
    assert events() == before and store.load(sid).stop_reason == "requires_approval"


async def test_multiple_requests_and_budget_survive_approval(host, monkeypatch):
    sdk()
    config = configured(host, demo=server(max_calls=2))
    count = 0

    async def stream(*args, **kwargs):
        nonlocal count
        count += 1
        if count <= 3:
            yield StreamEvent("tool_call", tool_name="mcp__demo__lookup", tool_call_id=f"call{count}",
                              tool_args_raw=json.dumps({"number": count}))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("fixture", config)
    sid = state.session_id
    for step in (1, 2):
        assert state.stop_reason == "requires_approval" and state.step == step
        assert events().count(f"lookup {step}") == 0
        request = await app.approval_details(sid, config)
        state = await app.decide_approval(sid, request["token"], "approve", config)
        with pytest.raises(ValueError):
            await app.decide_approval(sid, request["token"], "approve", config)
    assert state.finished and state.step == 4 and "额度" in state.messages[-2]["content"]
    assert [e for e in events() if e.startswith("lookup")] == ["lookup 1", "lookup 2"]
    store = SessionStore(config.session_dir)
    evidence = store.diagnostics(sid)["tool_evidence"]
    assert evidence["approval_required"] == evidence["approved_results"] == 2
    assert store.load(store.import_session(store.export(sid, Path("export.jsonl")))).finished


@pytest.mark.parametrize("stage", ["choose_approval", "finish_approval"])
async def test_approval_write_failure(host, monkeypatch, stage):
    sdk()
    config = configured(host, demo=server())
    sid, token = await pause(config, monkeypatch, args={"number": 12})
    store = SessionStore(config.session_dir)

    def fail(*args, **kwargs):
        raise OSError("fixture")

    monkeypatch.setattr(store, stage, fail)
    with pytest.raises(OSError, match="fixture"):
        await app.decide_approval(sid, token, "approve", config, store=store)
    with store.claim(sid):
        state = store.load(sid, allow_pending=True)
    if stage == "choose_approval":
        assert state.stop_reason == "requires_approval" and "lookup 12" not in events()
    else:
        assert state.stop_reason == "interrupted_tools"
        with pytest.raises(UncertainSessionError):
            await app.decide_approval(sid, token, "approve", config)
        assert events().count("lookup 12") == 1
    assert events()[-1] == "stop"


def test_mcp_redaction(host):
    from coding_agent.host.console.render import approval_text
    from coding_agent.host.console.json_events import event_record
    from agent_core.events import RunEvent
    args = {"nested": [{"accessToken": "hide-me", "password": "value"}],
            "query": "sk-synthetic", "number": 12}
    fn = {"name": "mcp__demo__lookup", "arguments": json.dumps(args)}
    request = {"approval_contract": 4, "call": {"function": fn, "id": "id"},
               "workspace": host.workspace, "token": "approval-id"}
    body = approval_text(request, host, interactive=True)
    assert "demo" in body and "lookup" in body and "approval-id" not in body
    event = RunEvent("tool_start", "run", 1, "sid", 1, {"tool_name": fn["name"], "arguments": fn["arguments"]})
    for text in (body, approval_text(request, host), event_record(event, ())["data"]["arguments"]):
        assert "12" in text and "[REDACTED]" in text
        assert not any(word in text for word in ("hide-me", "value", "sk-synthetic"))


def test_cli_json_pause_offline_inspection_and_one_shot_approval(host, monkeypatch):
    from typer.testing import CliRunner
    from coding_agent.host.main import app as cli

    sdk()
    settings = {"enabled": True, "servers": {"demo": server()}}
    (Path.home() / ".coding-agent/settings.json").write_text(
        json.dumps({"mcpProjects": {str(host._bound_root): settings}}))
    requests = []

    async def stream(messages, *args, **kwargs):
        requests.append(messages)
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_name="mcp__demo__lookup", tool_call_id="one",
                              tool_args_raw='{"number": 8}')
            yield StreamEvent("tool_call", tool_name="mcp__demo__lookup", tool_call_id="two",
                              tool_args_raw='{"number": 9}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    runner = CliRunner()
    run = runner.invoke(cli, ["run", "fixture", "--json"])
    assert run.exit_code == 1 and "requires_approval" in run.output, run.output
    store = SessionStore(host.session_dir)
    sid, = store.list_sessions()
    token = asyncio.run(app.approval_details(sid, host))["token"]
    args = ["approval", sid]
    inspect = runner.invoke(cli, args)
    assert inspect.exit_code == 0 and "MCP" in inspect.output and "lookup" in inspect.output
    assert token in "".join(inspect.output.split())
    assert runner.invoke(cli, args + ["--decision", "cancel", "--token", token]).exit_code == 1
    assert events()[1:] == ["stop"] and len(requests) == 1
    approved = runner.invoke(cli, args + ["--decision", "approve", "--token", token])
    assert approved.exit_code == 0, approved.output
    assert len(requests) == 2 and store.load(sid).finished
    assert [e for e in events() if e.startswith("lookup")] == ["lookup 8"]


async def test_never_does_not_grant_even_full_access(host):
    sdk()
    config = replace(configured(host, demo=server()), permissions="full-access", approval_policy="never")
    runtime = await AgentBuilder.build(config)
    async with runtime.turn([]) as caps:
        result = await caps.registry.get("mcp__demo__lookup").execute(number=3)
        assert not result.ok and not result.meta.get("requires_approval")
    assert "lookup 3" not in events()


async def test_recheck_declaration_and_revocation_at_tool_start(host, monkeypatch):
    sdk()
    path = Path.home() / ".coding-agent/settings.json"
    options = server()
    settings = {"enabled": True, "servers": {"demo": options}}
    path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): settings}}))
    sid, token = await pause(host, monkeypatch, args={"number": 17})
    original = client._list

    async def changed(*args):
        entries = await original(*args)
        entries["lookup"].description = "changed"
        return entries

    with monkeypatch.context() as patch:
        patch.setattr(client, "_list", changed)
        with pytest.raises(ValueError, match="声明"):
            await app.decide_approval(sid, token, "approve", host)
    assert SessionStore(host.session_dir).load(sid).stop_reason == "requires_approval"
    assert "lookup 17" not in events() and events()[-1] == "stop"

    def revoke(event):
        if event.kind == "tool_start":
            options["enabled"] = False
            path.write_text(json.dumps({"mcpProjects": {str(host._bound_root): settings}}))

    state = await app.decide_approval(sid, token, "approve", host, on_event=revoke)
    assert state.finished and "失效" in state.messages[-2]["content"]
    assert "lookup 17" not in events() and events()[-1] == "stop"


def _approve_until_result(config, sid, token, ready):
    store = SessionStore(config.session_dir)

    def block_write(*args):
        ready.set()
        # The parent kills this process after checking the live session lock.
        import time
        time.sleep(30)
        raise TimeoutError

    store.finish_approval = block_write
    asyncio.run(app.decide_approval(sid, token, "approve", config, store=store))


async def test_concurrent_approval_and_crash_before_result(host, monkeypatch):
    import multiprocessing

    sdk()
    config = configured(host, demo=server())
    sid, token = await pause(config, monkeypatch, args={"number": 17})
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(Path.home()))
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    child = ctx.Process(target=_approve_until_result, args=(config, sid, token, ready))
    child.start()
    try:
        async with asyncio.timeout(15):
            while not ready.is_set():
                assert child.is_alive()
                await asyncio.sleep(.02)
        assert events().count("lookup 17") == 1
        with pytest.raises(RuntimeError, match="另一个进程"):
            await app.decide_approval(sid, token, "approve", config)
        with pytest.raises(RuntimeError, match="另一个进程"):
            await app.resume_task(sid, config)
    finally:
        child.kill()
        child.join(5)
    assert not child.is_alive()
    store = SessionStore(config.session_dir)
    with store.claim(sid):
        assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"
    with pytest.raises(UncertainSessionError):
        await app.resume_task(sid, config)
    with pytest.raises(UncertainSessionError):
        await app.decide_approval(sid, token, "approve", config)
    assert events().count("lookup 17") == 1
