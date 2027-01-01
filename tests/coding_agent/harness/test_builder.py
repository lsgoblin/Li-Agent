"""默认组合的入口一致性、工作区隔离与实例所有权。"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coding_agent.host import runtime as app
from coding_agent.cli.main import app as cli
from coding_agent.host.config import Config, PROJECT_RESOURCE_TRUST
from coding_agent.core.context import SummaryResult
from coding_agent.host.extensions import ExtensionRuntime, WorkspaceExtensions
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.lifecycle import AgentRuntime
from coding_agent.host.workspace import bind_workspace
from coding_agent.sdk import AgentSession
from tests.coding_agent.test_rpc import make_server


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    for name, value in dict(API_KEY="unused", BASE_URL="http://127.0.0.1:1", MODEL="local",
                            SESSION_DIR=str(tmp_path / "sessions"), DISCOVERY_TOOLS="true").items():
        monkeypatch.setenv("AGENT_" + name, value)
    return tmp_path


@pytest.fixture
def snapshots(monkeypatch):
    seen = []
    original = AgentRuntime.turn

    @asynccontextmanager
    async def observe(self, *args, **kwargs):
        async with original(self, *args, **kwargs) as caps:
            if kwargs.get("activate", True) and (Path(caps.config.workspace) / "AGENTS.md").exists():
                result = await caps.registry.get("read").execute(path="AGENTS.md")
                assert result.ok and "target-rules" in result.content
            seen.append(caps)
            yield caps

    monkeypatch.setattr(AgentRuntime, "turn", observe)
    return seen


def test_cli_sdk_rpc_default_composition(workspace, snapshots, monkeypatch):
    # 强制在首次请求前超预算，不发送模型请求。
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "8001")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "4000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
    result = CliRunner().invoke(cli, ["run", "check", "-w", str(workspace), "--no-stream"])
    assert result.exit_code == 1, result.output
    config = Config.from_env(workspace=str(workspace))
    session = AgentSession(config)
    assert asyncio.run(session.submit("check")).stop_reason == "context_overflow"
    assert session.session_id

    async def rpc():
        server, _ = make_server(workspace)
        await server._handle_line(b'{"id":1,"type":"submit","message":"check"}\n')
        await server._run.task
        assert server._last_end["stop_reason"] == "context_overflow"

    asyncio.run(rpc())
    assert len(snapshots) == 3
    first = snapshots[0]
    assert "grep" in first.registry.names()
    for caps in snapshots[1:]:
        assert caps.config == first.config
        assert caps.registry.schemas() == first.registry.schemas()
        assert caps.prompt == first.prompt
        assert caps.registry.get("bash") is not first.registry.get("bash")


async def test_cancel_releases_only_owned_instance(workspace, monkeypatch):
    config = Config.from_env(workspace=str(workspace))
    borrowed = WorkspaceExtensions(local=ExtensionRuntime(root=workspace))
    released = []
    monkeypatch.setattr(WorkspaceExtensions, "cleanup", lambda self: released.append(self))
    for group in (borrowed, None):
        runtime = await AgentBuilder.build(config, group)
        with pytest.raises(asyncio.CancelledError):
            async with runtime.turn([]) as caps:
                raise asyncio.CancelledError
        if group is borrowed:
            assert caps.extensions is borrowed and not released
        else:
            assert len(released) == 1 and released[0] is caps.extensions


async def test_scope_and_rules_are_turn_local(workspace):
    rules = workspace / "AGENTS.md"
    rules.write_text("first-rule")
    runtime = await AgentBuilder.build(Config.from_env(workspace=str(workspace)))
    async with runtime.turn([{"role": "user", "content": "只能在工作区内写入"}], delegation=True) as first:
        assert "delegate_task" not in first.registry.names()
        assert "first-rule" in first.prompt[0] and "禁止写入 /tmp" in first.prompt[0]
        rules.write_text("second-rule")
        async with runtime.turn([], delegation=True) as second:
            assert "delegate_task" in second.registry.names()
            assert "second-rule" in second.prompt[0] and "禁止写入 /tmp" not in second.prompt[0]
            assert "first-rule" in first.prompt[0]
            assert first.registry.get("bash") is not second.registry.get("bash")


async def test_bound_session_rebuilds_for_resume_compact_and_branch(workspace, snapshots, monkeypatch):
    old, target = workspace / "old", workspace / "target"
    for path in (old, target):
        (path / ".coding-agent").mkdir(parents=True)
        (path / "AGENTS.md").write_text(path.name + "-rules")
    user = Path.home() / ".coding-agent"
    user.mkdir(parents=True)
    (user / "settings.json").write_text(json.dumps({
        PROJECT_RESOURCE_TRUST: {str(target): True}, "runtime": {"modelMaxRetries": 3}}))
    (old / ".coding-agent/settings.json").write_text('{"runtime":{"modelMaxRetries":7}}')
    (target / ".coding-agent/settings.json").write_text('{"runtime":{"discoveryTools":false}}')
    monkeypatch.delenv("AGENT_MODEL_MAX_RETRIES", raising=False)
    config = Config.from_env(workspace=str(old), trust_project_resources=True, trust_project_extensions=True)
    assert config.model_max_retries == 7
    group = WorkspaceExtensions(local=ExtensionRuntime(root=old))
    store = SessionStore(config.session_dir)
    sid = store.new_session("first", workspace=target)
    state = store.load(sid)
    for step in (1, 2):
        if step == 2:
            state = state.next_turn("next")
            store.append_step(sid, state)
        state.messages.append({"role": "assistant", "content": "done" * 500})
        state = replace(state, finished=True, stop_reason="done", step=step)
        store.append_step(sid, state)
    child = store.fork(sid, turn=1, summary=True)

    async def summary(*args, **kwargs):
        return SummaryResult(text="short")

    monkeypatch.setattr(app, "summarize", summary)
    monkeypatch.setattr("coding_agent.core.context.summarize", summary)
    await app.resume_task(sid, config, store=store, extension_runtime=group)
    await app.compact_session(sid, config, store=store, extension_runtime=group)
    item = await app.summarize_branch(child, config, store=store, extension_runtime=group)
    assert item["text"] == "short"
    assert len(snapshots) == 3
    for caps in snapshots:
        assert caps.config.workspace == str(target)
        assert caps.config.model_max_retries == 3 and caps.config.discovery_tools
        assert caps.config.trust_project_extensions is None
        assert caps.extensions is not group
        assert "target-rules" in caps.prompt[0] and "old-rules" not in caps.prompt[0]
        assert not (await caps.registry.get("read").execute(path="AGENTS.md")).ok
    assert bind_workspace(config, str(target)).trust_project_resources is None


async def test_explicit_denial_takes_priority_over_borrowed_extensions(workspace):
    config = Config.from_env(workspace=str(workspace), trust_project_extensions=False)
    borrowed = WorkspaceExtensions(local=ExtensionRuntime(root=workspace, active=True))
    runtime = await AgentBuilder.build(config, borrowed)
    async with runtime.turn([]) as caps:
        assert caps.extensions is not borrowed
    assert borrowed.active
    other = workspace / "other"
    other.mkdir()
    assert bind_workspace(config, str(other)).trust_project_extensions is False


@pytest.mark.parametrize("relative", [True, False])
def test_rebind_uses_original_workspace(workspace, monkeypatch, relative):
    monkeypatch.delenv("AGENT_MODEL_MAX_RETRIES", raising=False)
    (workspace / ".coding-agent").mkdir()
    (workspace / ".coding-agent/settings.json").write_text('{"runtime":{"modelMaxRetries":7}}')
    target = workspace / "other"
    target.mkdir()
    config = Config.from_env(workspace="." if relative else str(workspace),
                             trust_project_resources=True, trust_project_extensions=True)
    config = replace(config, trust_project_skills=True)
    assert config.model_max_retries == 7
    if relative:
        monkeypatch.chdir(target)
    else:
        config = replace(config, workspace=str(target))
    bound = bind_workspace(config, config.workspace)
    assert (bound.model_max_retries, bound.trust_project_resources,
            bound.trust_project_extensions, bound.trust_project_skills) == (2, None, None, None)


def test_rebind_preserves_sdk_retries(workspace, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_MAX_RETRIES", raising=False)
    config = replace(Config.from_env(workspace=str(workspace)), model_max_retries=0)
    target = workspace / "other"
    target.mkdir()
    bound = bind_workspace(config, str(target))
    assert bound.model_max_retries == 0
    assert bind_workspace(bound, str(workspace)).model_max_retries == 0


@pytest.fixture
def local_extension(workspace):
    from tests.coding_agent.test_extension_runtime import SOURCE

    entry = workspace / ".coding-agent/extensions/extension.py"
    entry.parent.mkdir(parents=True)
    log = workspace / "events"
    entry.write_text(SOURCE % str(log))
    return entry, log


@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("reuse", [False, True])
async def test_revoked_extension_is_not_borrowed(workspace, local_extension, single, reuse):
    from coding_agent.host.config import PROJECT_EXTENSION_TRUST

    settings = Path.home() / ".coding-agent/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({PROJECT_EXTENSION_TRUST: {str(workspace): True}}))
    config = Config.from_env(workspace=str(workspace))
    owner = await AgentBuilder.build(config)
    _, log = local_extension
    async with owner.turn([]) as active:
        assert "extension_echo" in active.registry.names()
        borrowed = active.extensions.local if single else active.extensions
        if reuse:
            runtime = await AgentBuilder.build(config, borrowed)
            async with runtime.turn([]) as allowed:
                assert allowed.extensions is borrowed
        settings.write_text(json.dumps({PROJECT_EXTENSION_TRUST: {str(workspace): False}}))
        if not reuse:
            runtime = await AgentBuilder.build(config, borrowed)
        async with runtime.turn([]) as caps:
            assert "extension_echo" not in caps.registry.names()
        assert borrowed.active and log.read_text().splitlines() == ["activate"]
    assert log.read_text().splitlines() == ["activate", "cleanup"]


async def test_cancel_during_activation(workspace, local_extension):
    entry, log = local_extension
    entry.write_text(entry.read_text().replace('note("activate")',
                     'note("activate")\n    import asyncio\n    raise asyncio.CancelledError'))
    runtime = await AgentBuilder.build(Config.from_env(workspace=str(workspace), trust_project_extensions=True))
    with pytest.raises(asyncio.CancelledError):
        async with runtime.turn([]):
            pytest.fail("激活取消后不应进入轮次")
    assert log.read_text().splitlines() == ["activate", "cleanup"]


@pytest.mark.parametrize("same_path", [True, False])
def test_rebind_after_project_root_changes(workspace, same_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_MAX_RETRIES", raising=False)
    child = workspace / "child"
    (child / ".coding-agent").mkdir(parents=True)
    (child / ".coding-agent/settings.json").write_text('{"runtime":{"modelMaxRetries":7}}')
    config = Config.from_env(workspace=str(child), trust_project_resources=True, trust_project_extensions=True)
    assert config.model_max_retries == 7
    (workspace / ".git").mkdir()
    rebound = bind_workspace(config, str(child if same_path else workspace))
    assert rebound.trust_project_extensions is None
    assert rebound.trust_project_resources is None
    assert rebound.model_max_retries == 2


async def test_old_runtime_rejects_changed_project_before_loading_extensions(workspace, local_extension):
    child = workspace / "child"
    child.mkdir()
    config = Config.from_env(workspace=str(child), trust_project_extensions=True)
    runtime = await AgentBuilder.build(config)
    (workspace / ".git").mkdir()
    with pytest.raises(ValueError, match="项目根"):
        async with runtime.turn([]):
            pass
    assert not local_extension[1].exists()
    rebuilt = await AgentBuilder.build(config)
    async with rebuilt.turn([]) as caps:
        assert "extension_echo" not in caps.registry.names()


@pytest.mark.parametrize("single", [False, True])
async def test_disabled_legacy_refresh_and_borrow(workspace, local_extension, single):
    from coding_agent.host.extensions import can_borrow_extensions, refresh_chat_extension

    _, log = local_extension
    config = Config.from_env(workspace=str(workspace), trust_project_extensions=True)
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=workspace, reserved_commands=(), reload=True)
    old = group.local
    assert "hello" in old.commands
    disabled = replace(config, disabled_plugins=("project.legacy",))
    borrowed = old if single else group
    assert not can_borrow_extensions(borrowed, disabled)
    agent = await AgentBuilder.build(disabled, borrowed)
    async with agent.turn([]) as caps:
        assert "extension_echo" not in caps.registry.names() and not caps.extensions.commands
    assert log.read_text().splitlines() == ["activate"]
    group, _ = refresh_chat_extension(group, disabled, root=workspace, reserved_commands=(), reload=False)
    assert not group.commands and not old.active and not old.tools.names() and not old.hooks and not old.transforms
    group.cleanup()
    assert log.read_text().splitlines() == ["activate", "cleanup"]


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("borrow", [False, True])
async def test_expired_turn_denies_saved_write(workspace, cancel, borrow):
    borrowed = ExtensionRuntime(root=workspace, active=True) if borrow else None
    agent = await AgentBuilder.build(Config.from_env(workspace=str(workspace)), borrowed)

    async def run():
        async with agent.turn([]) as caps:
            saved.append(caps.registry.get("write").execute)
            assert (await saved[0](path="allowed", content="ok")).ok
            if cancel:
                raise asyncio.CancelledError

    saved = []
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await run()
    else:
        await run()
    assert not (await saved[0](path="expired", content="no")).ok
    assert not (workspace / "expired").exists()
    if borrow:
        assert borrowed.active
        borrowed.cleanup()


async def test_cancel_before_borrow_check_closes_only_owned_tools(workspace, monkeypatch):
    from coding_agent.host import lifecycle
    from coding_agent.host.tool_registry import BuiltinTools

    closed = []
    tools = BuiltinTools()

    async def release():
        closed.append("tools")

    tools.close_callbacks.append(release)
    borrowed = ExtensionRuntime(root=workspace, active=True)
    agent = await AgentBuilder.build(Config.from_env(workspace=str(workspace)), borrowed)
    monkeypatch.setattr(lifecycle, "build_default_registry", lambda *args, **kwargs: tools)

    def cancel(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(lifecycle, "can_borrow_extensions", cancel)
    with pytest.raises(asyncio.CancelledError):
        async with agent.turn([]):
            pytest.fail("turn should not open")
    assert closed == ["tools"]
    assert borrowed.active
