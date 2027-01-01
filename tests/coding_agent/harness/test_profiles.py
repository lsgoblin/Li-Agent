"""可信组合的选择、装配和入口边界。不需要配置真实服务商。"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import io
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_core.events import RunEvent
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as app
from coding_agent.plugin_runtime.providers import ModelAdapter
from coding_agent.host import main
from coding_agent.plugins.entry.rpc.rpc import RpcServer, _Writer
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import apply_preset, session_binding
from coding_agent.host.services import open_store, turn_plan
from coding_agent.plugin_runtime.profile import HarnessProfile, Service
from coding_agent.host.profiles import read_profile, requested_profile
from coding_agent.sdk import AgentSession


@pytest.fixture
def home(tmp_path, monkeypatch):
    base = tmp_path / "home"
    user = base / ".coding-agent"
    user.mkdir(parents=True)
    root = tmp_path / "project"
    (root / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: base)
    monkeypatch.chdir(root)
    monkeypatch.setenv("AGENT_API_KEY", "secret-only-for-test")
    monkeypatch.setenv("AGENT_MODEL", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    (user / "profiles.toml").write_text(
        '[profile.worker]\npreset="minimal"\nloop="builtin.loop.serial"\nentry="builtin.entry.rpc"\n'
        'session_store="builtin.session.memory"\n[profile.worker.models]\nopenai="builtin.model.openai"\n'
        '[profile.interactive]\nentry="builtin.entry.fullscreen"\n')
    return user


def test_profile_from_user_only_and_explicit_cli_override(home, monkeypatch):
    Path(".coding-agent/settings.json").write_text('{"harnessProfile":"forged"}')
    Path(".coding-agent/profiles.toml").write_text('[profile.worker]\npreset="coding"')
    Path(".env").write_text('AGENT_HARNESS_PROFILE=forged\n')
    assert Config.from_env().harness == HarnessProfile()
    (home / "settings.json").write_text('{"harnessProfile":"worker"}')
    config = Config.from_env()
    assert config.preset == "minimal" and config.harness.temporary
    assert isinstance(open_store(config), MemorySessionStore)
    assert main._cli_entry(read_profile("interactive")) == ("chat", ("--full-screen",))
    runner = CliRunner()
    monkeypatch.delenv("AGENT_API_KEY")
    result = runner.invoke(main.app, ["services"])
    assert result.exit_code == 0
    assert "loop = builtin.loop.serial" in result.stdout and "model.openai = builtin.model.openai" in result.stdout
    result = runner.invoke(main.app, ["--profile", "interactive", "services"])
    assert result.exit_code == 0 and "entry = builtin.entry.fullscreen" in result.stdout
    assert "loop = builtin.loop.default" in result.stdout
    assert requested_profile.get() is None
    assert not Path(config.session_dir).exists()


def test_profile_can_select_stdio_entry_without_starting_network_listener(home, monkeypatch):
    called = []
    monkeypatch.setattr(main, "run_rpc", lambda config: called.append(config) or 0)
    result = CliRunner().invoke(main.app, ["--profile", "worker"])
    assert result.exit_code == 0
    assert len(called) == 1 and called[0].harness.temporary and called[0].preset == "minimal"
    assert requested_profile.get() is None


@pytest.mark.parametrize("body", [
    'loop="other.module:entry"', 'loop="project.unsafe"', 'session_store="builtin.session.missing"',
    'key="do-not-print"', 'loop="builtin.loop.serial"\nloop="bad"', 'models={unknown="builtin.model.openai"}',
    'models={openai="builtin.model.gemini"}', 'preset=false', 'entry="builtin.entry.http"',
])
def test_invalid_profiles_do_not_start_or_leak_values(home, body):
    (home / "profiles.toml").write_text("[profile.test]\n" + body)
    result = CliRunner().invoke(main.app, ["--profile", "test", "services"])
    assert result.exit_code == 2
    assert "do-not-print" not in result.output
    assert requested_profile.get() is None


def test_no_profile_redirection_to_project(home):
    path = home / "profiles.toml"
    path.rename(Path("untrusted"))
    path.symlink_to(Path("untrusted").resolve())
    with pytest.raises(ValueError, match="无法读取"):
        read_profile("worker")


async def test_replacement_factories_use_only_bound_operations_and_revoke_on_exit(home):
    calls = []

    @asynccontextmanager
    async def bind(loop):
        calls.append("open")
        try:
            yield
        finally:
            calls.append("closed")

    def adapter(target, transports):
        assert target.model == "unused" and target.api_key not in repr(target)
        calls.append("bind")
        return transports["openai"]

    def instrument(default):
        async def inspect(task, *, initial_state, tools, **kw):
            assert isinstance(tools, AlternateRegistry)
            assert tools.names() == ["read"]
            calls.append("loop")
            return initial_state
        return inspect

    def policy(cfg):
        calls.append("budget")
        return CompactPolicy(cfg.input_token_budget)

    class AlternateRegistry(ToolRegistry):
        pass

    factories = (
        Service("local.protocol", "model.openai", lambda deps: ModelAdapter(adapter, lambda *_: None)),
        Service("local.readonly", "loop", lambda deps: instrument, scope="turn", activate=bind),
        Service("local.registry", "tools", lambda deps: AlternateRegistry),
        Service("local.budget", "context.policy", lambda deps: policy),
        Service("local.sessions", "session_store", lambda deps: MemorySessionStore),
    )
    profile = HarnessProfile("embedded", tuple((s.name, s.plugin_id) for s in factories), factories, "minimal")
    config = replace(Config.from_env(), harness=profile)
    assert turn_plan(config).sources["context.policy"] == "local.budget"
    runtime = await AgentBuilder.build(config)
    async with runtime.turn([], activate=False) as preview:
        assert isinstance(preview.registry, AlternateRegistry) and not calls
    assert not preview.services
    store = open_store(config)
    session = AgentSession(config, store=store)
    state = await session.submit("local")
    assert state.session_id == session.session_id
    assert calls[0] == "open" and calls[-2:] == ["loop", "closed"]
    assert calls.count("budget") == 1 and calls.count("bind") == 2
    assert not Path(config.session_dir).exists()
    before = store.load(state.session_id)
    with pytest.raises(ValueError, match="预设"):
        app.session_config(replace(config, harness=HarnessProfile()), store, state.session_id)
    assert store.load(state.session_id) == before


async def test_missing_implementation_refuses_before_creation_and_builtin_digest_is_stable(home):
    config = Config.from_env()
    bad = replace(config, harness=HarnessProfile(bindings=(("loop", "builtin.missing"),)))
    store = SessionStore(config.session_dir)
    with pytest.raises(ValueError, match="builtin.missing"):
        await app.run_task("do not start", bad, store=store)
    assert not store.list_sessions()
    a = apply_preset(replace(config, preset="minimal"))
    b = apply_preset(replace(config, harness=read_profile("worker")))
    assert session_binding(a) == session_binding(b)
    assert open_store(config, store) is store
    assert isinstance(open_store(config, temporary=True), MemorySessionStore)
    assert type(open_store(config)) is SessionStore


def test_selected_backend_must_implement_security_transactions(home):
    service = Service("host.fake", "session_store", lambda deps: lambda _: object())
    profile = HarnessProfile(bindings=((service.name, service.plugin_id),), providers=(service,))
    with pytest.raises(ValueError, match="受控操作"):
        open_store(replace(Config.from_env(), harness=profile))


@pytest.mark.parametrize("mode", ["missing", "wrong_event", "wrong_state"])
async def test_rpc_missing_start_responds_without_rebinding(home, mode):
    async def no_start(task, *, initial_state, **kwargs):
        if mode == "wrong_event":
            await kwargs["on_event"](RunEvent("run_start", "unit", 1, "0" * 32, 0))
        if mode == "wrong_state":
            return replace(initial_state, session_id="0" * 32)
        return initial_state

    service = Service("host.no_start", "loop", lambda deps: lambda run: no_start)
    profile = HarnessProfile(bindings=(("loop", service.plugin_id),), providers=(service,))
    output = io.BytesIO()
    server = RpcServer(replace(Config.from_env(), harness=profile), stdout=output)
    server._writer = _Writer(output)
    server.session_id = "previous"
    await asyncio.wait_for(server._dispatch({"id": 1, "type": "new", "message": "local"}), 5)
    response = json.loads(output.getvalue())
    assert not response["success"]
    if mode == "missing":
        assert "run_start" in response["error"]
    assert server.session_id == "previous" and server.last_state is None


async def test_callable_only_summary_factory_keeps_v1_branch_contract(home, monkeypatch):
    from coding_agent.host.services import branch_summarizer, context_provider
    from coding_agent.plugins.context.summary.strategy import SummaryContext

    def custom(*args, **options):
        return SummaryContext(*args, **options)

    async def branch():
        return "local"

    service = Service("local.summary", "context.summary", lambda _: custom)
    profile = HarnessProfile(bindings=((service.name, service.plugin_id),), providers=(service,))
    config = replace(Config.from_env(), harness=profile)
    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", branch)
    for disabled in ((), ("builtin.context.summary",)):
        current = replace(config, disabled_plugins=disabled)
        runtime = await AgentBuilder.build(current)
        async with runtime.turn([], activate=False) as preview:
            assert preview.registry.names()
        provider = context_provider(current)
        assert provider.create is custom
        run = branch_summarizer(current, provider)
        if disabled:
            with pytest.raises(ValueError, match="context.summary"):
                await run()
        else:
            assert await run() == "local"
