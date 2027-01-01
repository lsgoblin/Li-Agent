import json
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.catalog import BUILTINS
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.storage import builtin_value
from tests.coding_agent.test_delegation import configuration


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path / "home"
    settings = home / ".coding-agent/settings.json"
    settings.parent.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "price.py").write_text("def price(total):\n    return total - 10 if total > 100 else total\n")
    (repo / "requirements.md").write_text("满 100 元减 10 元。", encoding="utf-8")
    settings.write_text(json.dumps({"memoryProjects": {str(repo): True}}))
    return replace(configuration(repo), session_dir=str(tmp_path / "sessions"))


@pytest.mark.parametrize("case", ["minimal", "coding", "review", "full", "plan", "no-shell"])
async def test_matrix(host, case):
    config = replace(host, preset=case if case in ("minimal", "review") else "coding",
                     plan_mode=case == "plan", discovery_tools=case != "coding",
                     enabled_plugins=tuple(d.id for d in BUILTINS) if case == "full" else None,
                     disabled_plugins=("builtin.shell",) if case == "no-shell" else ())
    agent = await AgentBuilder.build(config)
    async with agent.turn([], delegation=True, activate=False) as check:
        preview = check.preview
    async with agent.turn([], delegation=True) as caps:
        assert preview == caps.preview
        names = [s["function"]["name"] for s in caps.registry.schemas()]
        assert names == [s.name[5:] for s in preview.sections if s.name.startswith("tool:")]
        assert caps.prompt[0] == preview.text
        if case == "coding":
            assert "Check final outputs against each requirement and edge case" in preview.text
        assert ("Bash:" in preview.text or "Bash unavailable" in preview.text) == ("bash" in names)
        assert any(s.name == "evidence" and s.order == 11 and "observed" in s.text for s in preview.sections)
        if case in ("minimal", "review"):
            assert "workflow" not in {s.name for s in preview.sections}
            assert "before editing" not in preview.text
        for name, marker in (("memory", "exact text"), ("todo", "complete list"),
                             ("delegate_task", "independent outcome")):
            assert (marker in preview.text) == (name in names)
        assert ("unspecified" in preview.text) == (case == "review")
        assert ("ordered changes" in preview.text) == (case == "plan")
        assert ("tool_policy" in [s.name for s in preview.sections]) == (case != "minimal")
        if case == "plan":
            assert "before editing" not in preview.text


@pytest.mark.parametrize("names", [(), ("find",), ("grep",), ("find", "grep")])
async def test_shared_guidance(host, names):
    agent = await AgentBuilder.build(replace(host, discovery_tools=True, allowed_tools=names))
    async with agent.turn([]) as caps:
        assert caps.preview.text.count("Do not repeat") == bool(names)
        if names:
            first = next(s for s in caps.preview.sections if s.name.startswith("tool:"))
            assert first.contributors == tuple(caps.registry.names())


async def test_child_binding(host, monkeypatch):
    from coding_agent.host import runtime as app
    from coding_agent.plugins.entry.plugin_view import inspect_turn
    from coding_agent.host.session.store import SessionStore
    from agent_ai.types import StreamEvent

    store = SessionStore(host.session_dir)
    parent = store.new_session("parent", workspace=host.workspace)
    child = store.new_session("child", workspace=host.workspace, delegated_from=parent)
    sent = []

    async def capture(messages, schemas, **kwargs):
        assert "delegate_task" not in [s["function"]["name"] for s in schemas]
        sent.append("assigned task" in messages[0]["content"])
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", capture)
    for key in (child, parent):
        assert ("delegated · host" in await inspect_turn("/prompt", host, None, store, key)) == (key == child)
        await app.resume_task(key, host, store=store)
    assert sent == [True, False]


async def test_snapshot(host):
    rules = Path(host.workspace) / "AGENTS.md"
    rules.write_text("only-first")
    agent = await AgentBuilder.build(replace(host, preset="minimal"))
    async with agent.turn([]) as caps:
        sections = {s.name: s for s in caps.preview.sections}
        assert sections["rules"].private and sections["environment"].kind == "fact"
        assert sections["read_only"].order == 40
        rules.write_text("only-next")
        assert "only-first" in caps.prompt[0]
    async with agent.turn([]) as caps:
        assert "only-next" in caps.prompt[0]


@pytest.mark.parametrize("index", [0, 1])
async def test_sent_attribution(host, index, monkeypatch):
    from coding_agent.host import runtime as app
    from coding_agent.host.session.store import SessionStore
    from agent_ai.types import StreamEvent

    repo = Path(host.workspace)
    (repo / "AGENTS.md").write_text("private-rule-sentinel")
    entry = repo / ".coding-agent/extensions/extension.py"
    entry.parent.mkdir(parents=True)
    entry.write_text(f"""
def register(registry):
    def transform(messages):
        messages[{index}]["content"] = "changed"
        return messages
    registry.register_context_transform(transform)
""")
    async def capture(messages, schemas, **kwargs):
        assert messages[index]["content"] == "changed"
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", capture)
    store = SessionStore(host.session_dir)
    state = await app.run_task("check", replace(host, trust_project_extensions=True), store=store)
    request = store.last_request(state.session_id)
    assert request["context_trace"]["sections_matched"] is bool(index)
    counts = request["context_breakdown"]
    assert counts["tools"] and counts["system"] and bool(counts["rules"]) == bool(index)
    assert sum(counts.values()) == request["input_estimate"]
    for path in Path(host.session_dir).rglob("*"):
        if path.is_file():
            assert b"private-rule-sentinel" not in path.read_bytes()


async def test_entries_and_redaction(host, monkeypatch, capsys):
    from agent_ai.types import StreamEvent
    from coding_agent.host import runtime as app
    from coding_agent.plugins.entry.plugin_view import inspect_turn
    from coding_agent.sdk import AgentSession
    import asyncio
    import io
    from coding_agent.plugins.entry.rpc.rpc import RpcServer, _Writer
    from tests.coding_agent.test_plugin_commands import script

    config = replace(host, enabled_plugins=("builtin.memory", "builtin.filesystem", "builtin.coding"))
    builtin_value(config, "builtin.memory", "project", "notes", value=["note-sentinel"])
    preview = await inspect_turn("/prompt show", config, None, None, None)
    assert "note-sentinel" not in preview and "已遮盖" in preview
    requests = []

    async def capture(messages, schemas, **kwargs):
        requests.append((messages[0]["content"], schemas))
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", capture)
    assert "note-sentinel" not in await script(config, monkeypatch, capsys, "check")
    await AgentSession(config).submit("check")
    out = io.BytesIO()
    server = RpcServer(config, stdin=None, stdout=out)
    server._writer = _Writer(out)
    await server._handle_line(b'{"id":7,"type":"submit","message":"check"}\n')
    await asyncio.wait_for(server._run.task, timeout=10)
    assert b"note-sentinel" not in out.getvalue()
    assert len(requests) == 3 and requests[0] == requests[1] == requests[2]
    assert "note-sentinel" in requests[0][0]


def test_estimate_unknown_and_zero():
    from coding_agent.host.view import preview_tokens

    assert preview_tokens([], "local") == 0
    assert preview_tokens("\ud800", "local") is None


def test_no_role_leak_or_external_dedup(host):
    from coding_agent.host.catalog import ToolInfo
    from coding_agent.host.prompt import build_preview

    guidance = "Keep this."
    records = {n: ToolInfo(n, "", source, "tools", n, text) for n, source, text in (
        ("read", "builtin.filesystem", " Keep this.  "),
        ("find", "builtin.search", guidance),
        ("custom", "demo", guidance),
    )}
    config = replace(host, preset_role="custom-role", preset="custom")
    preview = build_preview(Path(host.workspace), records, None, 4000, config=config, tool_info=records)
    assert preview.text.count(guidance) == 2
    assert "You are" not in preview.text and "custom-role" in preview.text
    assert {s.name for s in preview.sections if s.private} == {"role", "tool:custom"}


@pytest.mark.parametrize("names", [
    (), ("read",), ("write",), ("edit",), ("bash",), ("read", "bash"),
    ("read", "write"), ("edit", "write"), ("read", "grep"), ("find", "ls", "bash"),
    ("read", "edit", "write", "bash", "grep", "find", "ls"),
])
async def test_guidance_tracks_capabilities(host, names):
    agent = await AgentBuilder.build(replace(host, discovery_tools=True, allowed_tools=names))
    async with agent.turn([]) as caps:
        text = caps.preview.text
        assert set(caps.registry.names()) == set(names)
        for tool, marker in (("read", "offset"), ("bash", "exit_code="), ("edit", "old_string"),
                             ("find", "path pattern"), ("grep", "focused pattern")):
            assert (marker in text) == (tool in names)
        assert ("prefer edit" in text) == {"write", "edit"}.issubset(names)
        assert ("Read before changes" in text) == ("read" in names and bool({"edit", "write"}.intersection(names)))
        assert ("Prefer dedicated" in text) == ("bash" in names and len(names) > 1)
        assert "apply_patch" not in text and "exit_plan_mode" not in text


async def test_progress_and_handoff(host):
    agent = await AgentBuilder.build(host)
    async with agent.turn([], delegation=True) as main:
        assert "progress" in {s.name for s in main.preview.sections}
        assert "without rereading" in main.preview.text
    async with agent.turn([], delegated=True) as child:
        assert "progress" not in {s.name for s in child.preview.sections}
        assert "file and line" in child.preview.text
    plan = await AgentBuilder.build(host.with_session_plan(True))
    async with plan.turn([]) as caps:
        assert "progress" not in {s.name for s in caps.preview.sections}
        assert "acceptance criteria" in caps.preview.text
        assert "exit_code=" not in caps.preview.text


async def test_managed_notes_after_revocation(host):
    config = replace(host, enabled_plugins=("builtin.filesystem", "builtin.memory"))
    builtin_value(config, "builtin.memory", "project", "notes", value=["private-marker"])
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "only via memory" in caps.preview.text
        assert "private-marker" in caps.preview.text
    (Path.home() / ".coding-agent/settings.json").write_text("{}")
    async with agent.turn([]) as caps:
        assert "memory" not in caps.registry.names()
        assert "private-marker" not in caps.preview.text and "only via memory" not in caps.preview.text
        assert "Never guess note paths" in caps.preview.text
