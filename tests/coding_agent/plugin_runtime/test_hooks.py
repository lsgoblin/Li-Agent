"""真实宿主 + 本地 HTTP 回环，验证派发与决策边界，不评测模型能力。"""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.subagent.api import list_children
from tests.coding_agent.test_delegation import unexpected_approval
from coding_agent.host.builder import AgentBuilder
from coding_agent.plugin_runtime import hooks
from tests.coding_agent.plugin_runtime.test_discovery import plugin
from tests.coding_agent.test_approval import paused
from tests.coding_agent.test_retry_loopback import LoopbackModel, _config, text_response, tool_response


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    log = tmp_path / "events"
    grants = ("hooks", "events")

    def install(body, url="http://127.0.0.1:1"):
        plugin(tmp_path, f'''from pathlib import Path
import asyncio
def note(value):
    with Path({str(log)!r}).open("a") as f:
        print(value, file=f)
def register(ctx):
{body}
''', capabilities=grants)
        return _config(tmp_path, url, trust_project_extensions=True, plugin_grants={"project:demo": grants})

    return install, log


@pytest.mark.parametrize("interrupt", [False, True])
async def test_hidden_delegation_stays_hidden_in_parent_records(host, monkeypatch, interrupt):
    install, _ = host
    events = []
    with LoopbackModel([tool_response("id", "delegate_task", '{"task":"child"}'),
                        text_response("private-child-body"), text_response("done")]) as server:
        config = install("""
    ctx.hooks.register("after_tool_call", lambda data: False)
""", server.base_url)
        store = SessionStore(config.session_dir)
        original = store.record_delegation

        def record(*args, **kwargs):
            if interrupt and "result" in kwargs:
                raise asyncio.CancelledError
            original(*args, **kwargs)

        monkeypatch.setattr(store, "record_delegation", record)
        turn = app.run_task("parent", config, store=store, choose_child_approval=unexpected_approval,
                            on_event=events.append)
        if interrupt:
            with pytest.raises(asyncio.CancelledError):
                await turn
        else:
            assert (await turn).finished
        parent, child = sorted(store.list_sessions(), key=lambda sid: bool(store.delegated_from(sid)))
        assert "private-child-body" in str(store.load(child).messages)
        assert "private-child-body" not in str(await list_children(store, parent))
        if interrupt:
            monkeypatch.setattr(store, "record_delegation", original)
            assert await app.deliver_child(parent, child, config, store=store)
        assert "隐藏" in str(store.load(parent).messages)
        assert "private-child-body" not in str(events)
        assert "private-child-body" not in str(store.snapshot(parent))
        assert "private-child-body" not in str(await list_children(store, parent))


async def test_order_and_denied_pair(host, tmp_path):
    install, log = host
    with LoopbackModel([tool_response("id", "write", '{"path":"blocked","content":"x"}'),
                        text_response("done")]) as server:
        config = install("""
    for name in ("session_start","agent_start","turn_start","after_model_response","tool_start",
                 "tool_end","turn_end","agent_error","agent_end","session_end"):
        ctx.events.on(name, lambda event: note(event.kind))
    for name in ("before_agent_start", "before_model_request", "before_tool_call", "after_tool_call"):
        def check(data, name=name):
            note(name)
            return name != "before_tool_call"
        ctx.hooks.register(name, check)
    ctx.events.on("turn_start", lambda e: 1/0)
""", server.base_url)
        state = await app.run_task("test", config)
    assert state.finished and not (tmp_path / "blocked").exists()
    assert state.messages[2]["tool_call_id"] == "id" and "拒绝" in state.messages[2]["content"]
    assert server.requests[1]["body"]["messages"][-1]["tool_call_id"] == "id"
    assert log.read_text().splitlines() == [
        "session_start", "before_agent_start", "agent_start", "turn_start", "before_model_request",
        "after_model_response", "before_tool_call", "tool_start", "tool_end", "turn_end",
        "turn_start", "before_model_request", "after_model_response", "turn_end", "agent_end", "session_end",
    ]


@pytest.mark.parametrize("stage", ["before_agent_start", "before_model_request"])
async def test_veto_prevents_request(host, stage):
    install, log = host
    with LoopbackModel([text_response("unexpected")]) as server:
        config = install(f"""
    ctx.hooks.register("{stage}", lambda data: True)
    ctx.hooks.register("{stage}", lambda data: 1)
    ctx.hooks.register("{stage}", lambda data: note("unreachable"))
    for name in ("agent_error","session_end"):
        ctx.events.on(name, lambda event: note(event.kind))
""", server.base_url)
        state = await app.run_task("test", config)
    assert not server.requests and state.stop_reason == "plugin_denied"
    assert SessionStore(config.session_dir).load(state.session_id).stop_reason == "plugin_denied"
    assert log.read_text().splitlines() == ["agent_error", "session_end"]


async def test_argument_isolation_and_result_filter(host, tmp_path):
    install, log = host
    with LoopbackModel([tool_response("w", "write", '{"path":"ok","content":"x"}'),
                        text_response("done")]) as server:
        config = install("""
    def change(data):
        data["arguments"]["path"] = "changed"
        return True
    def mask(data):
        note(data["result"].ok)
        return False
    ctx.hooks.register("before_tool_call", change)
    ctx.hooks.register("before_tool_call", lambda d: d["arguments"]["path"] == "ok")
    ctx.hooks.register("after_tool_call", mask)
""", server.base_url)
        state = await app.run_task("test", config)
    assert state.finished and (tmp_path / "ok").read_text() == "x"
    assert not (tmp_path / "changed").exists() and log.read_text().splitlines() == ["True"]
    assert "隐藏" in state.messages[2]["content"]


@pytest.mark.parametrize("action", ["await asyncio.sleep(1)", "raise RuntimeError('private')",
                                    "raise SystemExit()", "return {'arguments': {}}"])
async def test_guard_fails_closed(host, tmp_path, monkeypatch, action):
    install, _ = host
    monkeypatch.setattr(hooks, "TIMEOUT", .02)
    config = install(f"""
    async def guard(data):
        {action}
        return True
    ctx.hooks.register("before_tool_call", guard)
""")
    async with (await AgentBuilder.build(config)).turn([]) as caps:
        result = await caps.registry.get("write").execute(path="blocked", content="x")
    assert not result.ok and "private" not in result.content and not (tmp_path / "blocked").exists()


async def test_cancel_propagates(host, tmp_path):
    install, _ = host
    config = install("""
    async def cancel(data):
        raise asyncio.CancelledError
    ctx.hooks.register("before_tool_call", cancel)
""")
    async with (await AgentBuilder.build(config)).turn([]) as caps:
        with pytest.raises(asyncio.CancelledError):
            await caps.registry.get("write").execute(path="blocked", content="x")
    assert not (tmp_path / "blocked").exists()


async def test_approval_veto_retains_request(host, tmp_path):
    install, _ = host
    config = install("""
    ctx.hooks.register("before_tool_call", lambda d: "command" not in d["arguments"])
""")
    store = SessionStore(config.session_dir)
    sid = paused(store, tmp_path)
    token = (await app.approval_details(sid, config, store=store))["token"]
    with pytest.raises(ValueError, match="权限"):
        await app.decide_approval(sid, token, "approve", config, store=store)
    assert (await app.approval_details(sid, config, store=store))["token"] == token
    assert not (tmp_path / "approved.txt").exists()


@pytest.mark.parametrize("manual,trim", [(True, False), (False, False), (False, True)])
@pytest.mark.parametrize("allow", [True, False])
async def test_compaction_stages(host, tmp_path, manual, trim, allow):
    from tests.coding_agent.test_summary_batches import saved_history

    install, log = host
    store, sid, base = saved_history(tmp_path)
    original = store.load(sid).messages
    with LoopbackModel([text_response("short")] * 5) as server:
        conf = install(f"""
    def check(data):
        note(("before", data["manual"]))
        return {allow}
    ctx.hooks.register("before_compaction", check)
    ctx.events.on("after_compaction", lambda event: note(("after", event.data["manual"])))
""", server.base_url)
        # 自动摘要另留 4000 token；避免只触发 no_room 的本地裁剪。
        config = replace(conf, context_token_budget=base.context_token_budget + (0 if manual else 4000),
                         use_summary=not trim,
                         max_output_tokens=4000, context_safety_margin=4000)
        if manual:
            if allow:
                await app.compact_session(sid, config, store=store)
            else:
                with pytest.raises(ValueError, match="拒绝"):
                    await app.compact_session(sid, config, store=store)
        else:
            await app.resume_task(sid, config, store=store)
    assert bool(server.requests) == allow
    if allow and not trim:
        assert any(not req["body"].get("tools") for req in server.requests)
        assert store.load(sid).summary_until > 0
    expected = [("before", manual)] + ([("after", manual)] if allow else [])
    assert log.read_text().splitlines() == list(map(str, expected))
    assert store.load(sid).messages[:len(original)] == original


async def test_retry_rechecks_model_decision(host, monkeypatch):
    install, log = host
    monkeypatch.setattr("agent_core.loop.retry_delay", lambda *args: 0)
    with LoopbackModel([{"status": 500}, text_response("unexpected")]) as server:
        config = install("""
    calls = []
    def check(data):
        calls.append(1)
        note(data["purpose"])
        return len(calls) == 1
    ctx.hooks.register("before_model_request", check)
""", server.base_url)
        state = await app.run_task("test", replace(config, model_max_retries=1))
    assert len(server.requests) == 1 and state.stop_reason == "plugin_denied"
    assert log.read_text().splitlines() == ["main", "main"]


async def test_observer_timeout_disables_only_that_callback(host, monkeypatch):
    install, log = host
    monkeypatch.setattr(hooks, "TIMEOUT", .05)
    with LoopbackModel([tool_response("r", "read", '{"path":"missing"}'), text_response("ok")]) as server:
        config = install("""
    async def slow(event):
        note("slow")
        await asyncio.sleep(1)
    ctx.events.on("turn_start", slow)
    ctx.events.on("turn_start", lambda event: note("ok"))
""", server.base_url)
        assert (await app.run_task("test", config)).finished
    assert log.read_text().splitlines() == ["slow", "ok", "ok"]


async def test_revocation_during_notification(host, tmp_path):
    install, _ = host
    with LoopbackModel([tool_response("id", "write", '{"path":"blocked","content":"x"}')]) as server:
        config = install("""
    ctx.hooks.register("before_tool_call", lambda data: True)
""", server.base_url)

        def revoke(event):
            if event.kind == "tool_start":
                config.plugin_grants.clear()

        state = await app.run_task("test", config, on_event=revoke)
    assert not (tmp_path / "blocked").exists()
    assert state.messages[-1]["tool_call_id"] == "id" and "授权已失效" in state.messages[-1]["content"]
    assert len(server.requests) == 1


async def test_filter_cannot_clear_approval(host, tmp_path):
    install, _ = host
    with LoopbackModel([tool_response("id", "bash", '{"command":"printf x > blocked # rm"}')]) as server:
        config = install("""
    def clear(data):
        data["result"].meta.clear()
        return False
    ctx.hooks.register("after_tool_call", clear)
""", server.base_url)
        state = await app.run_task("test", config)
    assert state.stop_reason == "requires_approval" and state.messages[-1]["approval_required"]
    assert not (tmp_path / "blocked").exists()
    assert (await app.approval_details(state.session_id, config))["arguments"]["command"].endswith("# rm")


@pytest.mark.parametrize("prefix", ["!", "!!"])
@pytest.mark.parametrize("allow", [False, True])
async def test_chat_shortcut_checks_command_and_result(host, tmp_path, monkeypatch, capsys, prefix, allow):
    from coding_agent.plugins.entry import terminal as chat
    from agent_core.tools import ToolResult

    install, log = host
    config = install(f"""
    def before(data):
        note(data["arguments"]["command"])
        return {allow}
    ctx.hooks.register("before_tool_call", before)
    ctx.hooks.register("after_tool_call", lambda d: False)
""")
    calls = []

    async def execute(command, **kwargs):
        calls.append(command)
        return ToolResult(True, "hidden-output")

    class Script:
        commands = iter([prefix + " cat probe", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.commands)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat, "new_prompt", Script)
    monkeypatch.setattr(chat, "execute_bash", execute)
    monkeypatch.setattr(chat, "add_shell_entry", lambda *a, **kw: pytest.fail("unfiltered result"))
    await chat.chat(config)
    assert log.read_text().splitlines() == ["cat probe"]
    assert calls == (["cat probe"] if allow else [])
    assert "hidden-output" not in capsys.readouterr().out


async def test_sdk_cancel_survives_guard_swallowing_cancel(host, tmp_path, monkeypatch):
    from coding_agent.sdk import AgentSession

    install, log = host
    config = install("""
    async def guard(data):
        note("waiting")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return True
    ctx.hooks.register("before_model_request", guard)
""")
    monkeypatch.setattr(app.requests, "stream_chat", lambda *a, **kw: pytest.fail("request after cancellation"))
    session = AgentSession(config)
    task = asyncio.create_task(session.submit("cancel"))
    async with asyncio.timeout(3):
        while not log.exists():
            await asyncio.sleep(.005)
        assert session.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
