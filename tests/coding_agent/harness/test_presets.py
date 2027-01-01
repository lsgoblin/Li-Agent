"""HAR-09 通过真实入口和会话日志验证组合与恢复。"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.main import app as cli
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.lifecycle import AgentRuntime
from coding_agent.sdk import AgentSession


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    for root in (home, tmp_path):
        (root / ".coding-agent/presets").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    for key, value in dict(API_KEY="unused", BASE_URL="http://127.0.0.1:1", MODEL="local",
                           SESSION_DIR=str(tmp_path / "sessions"), DISCOVERY_TOOLS="false").items():
        monkeypatch.setenv("AGENT_" + key, value)

    async def model(*args, **kwargs):
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    return Config.from_env(workspace=str(tmp_path))


@pytest.mark.parametrize("name,tools", [("minimal", {"read"}), ("review", {"read", "ls", "find", "grep"}),
                                         ("coding", {"read", "write", "bash", "edit"})])
def test_cli_and_sdk(host, name, tools, monkeypatch):
    if name == "review":
        host = replace(host, discovery_tools=True)
        monkeypatch.setenv("AGENT_DISCOVERY_TOOLS", "true")
    seen = []
    original = AgentRuntime.turn

    @asynccontextmanager
    async def observe(self, *args, **kwargs):
        async with original(self, *args, **kwargs) as caps:
            seen.append((set(caps.registry.names()), caps.prompt[0]))
            yield caps

    monkeypatch.setattr(AgentRuntime, "turn", observe)
    result = CliRunner().invoke(cli, ["run", "inspect", "--preset", name, "--no-stream"])
    assert result.exit_code == 0, result.output
    session = AgentSession(host, preset=name)
    assert asyncio.run(session.submit("inspect")).finished
    store = SessionStore(host.session_dir)
    assert store.preset(session.session_id)["name"] == name
    fork = store.fork(session.session_id)
    assert store.preset(fork) == store.preset(session.session_id)
    assert asyncio.run(AgentSession(host, session_id=fork).submit("again")).finished
    assert len(seen) == 3
    for actual, prompt in seen:
        assert actual == tools
        if name != "coding":
            assert "Bash:" not in prompt and "write:" not in prompt
    if name != "coding":
        with pytest.raises(ValueError, match="更换"):
            asyncio.run(AgentSession(host, session_id=fork, preset="coding").submit("again"))


async def test_layers(host):
    path = Path.home() / ".coding-agent/presets/mine.toml"
    path.write_text('role="Only inspect."\nmodel="alt"\ndisabled_plugins=["builtin.shell"]\n[plugin_config.example]\nx=1')
    host = replace(host, preset="mine", fallback_models=("alt",))
    project = Path(host.workspace) / ".coding-agent/presets/mine.toml"
    project.write_text("allowed_tools=[]")
    agent = await AgentBuilder.build(replace(host, trust_project_resources=False))
    async with agent.turn([]) as caps:
        assert caps.config.model == "alt" and "Only inspect." in caps.prompt[0]
        assert caps.config.preset_plugin_config == {"example": {"x": 1}}
        assert "bash" not in caps.registry.names() and "write" in caps.registry.names()
    agent = await AgentBuilder.build(replace(host, trust_project_resources=True))
    async with agent.turn([]) as caps:
        assert not caps.registry.names()


async def test_tighten(host):
    path = Path.home() / ".coding-agent/presets/mine.toml"
    path.write_text('read_only=false\nenabled_plugins=["builtin.filesystem","builtin.shell"]\nallowed_tools=["read","write","bash"]')
    agent = await AgentBuilder.build(replace(host, preset="mine", read_only=True, allowed_tools=("read", "bash")))
    async with agent.turn([], delegation=True) as caps:
        assert set(caps.registry.names()) == {"read"}
    agent = await AgentBuilder.build(replace(host, preset="review", allowed_tools=()))
    async with agent.turn([], delegation=True) as caps:
        assert not caps.registry.names()


@pytest.mark.parametrize("change", ["missing", "role", "version", "revoked", "removed", "mode"])
async def test_resume_blocked_before_append(host, change):
    path = Path.home() / ".coding-agent/presets/mine.toml"
    path.write_text('role="Check facts."')
    plugin = Path.home() / ".coding-agent/plugins/a"
    plugin.parent.mkdir()
    plugin.with_suffix(".py").write_text("def register(ctx): pass")
    manifest = plugin.with_suffix(".json")
    meta = dict(id="alpha", version="1", api_version=1, capabilities=["commands"])
    manifest.write_text(json.dumps(meta))
    host = replace(host, trust_project_extensions=True, plugin_grants={"user:alpha": ("commands",)})
    session = AgentSession(host, preset="mine")
    await session.submit("start")
    if change == "missing":
        path.unlink()
    elif change == "role":
        path.write_text('role="Other."')
    elif change == "revoked":
        host = replace(host, plugin_grants={})
    elif change == "removed":
        manifest.unlink()
    elif change == "mode":
        host = replace(host, read_only=True)
    else:
        manifest.write_text(json.dumps(dict(meta, version="2")))
    store = SessionStore(host.session_dir)
    before = store.load(session.session_id)
    with pytest.raises(ValueError, match="预设"):
        await AgentSession(host, session_id=session.session_id).submit("later")
    assert store.load(session.session_id) == before


@pytest.mark.parametrize("text", ["read_only=1", "allowed_tools=false", "grant=true", 'model="unknown"'])
async def test_invalid(host, text):
    (Path.home() / ".coding-agent/presets/mine.toml").write_text(text)
    with pytest.raises(ValueError):
        await AgentBuilder.build(replace(host, preset="mine"))


async def test_required_plugin_activation_denied(host):
    (Path.home() / ".coding-agent/presets/mine.toml").write_text('enabled_plugins=["builtin.shell", "guard"]')
    plugin = Path.home() / ".coding-agent/plugins/guard"
    plugin.parent.mkdir()
    plugin.with_suffix(".py").write_text("def register(ctx): raise RuntimeError()")
    plugin.with_suffix(".json").write_text(json.dumps(dict(id="guard", version="1", api_version=1)))
    host = replace(host, preset="mine", plugin_grants={"user:guard": ()}, trust_project_extensions=True)
    agent = await AgentBuilder.build(host)
    with pytest.raises(ValueError, match="必需插件"):
        async with agent.turn([]):
            pytest.fail("missing guard")


@pytest.mark.parametrize("name", ["minimal", "review"])
async def test_shell_and_model_write_are_blocked(host, name, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as chat
    host = replace(host, preset=name)

    class Script:
        commands = iter(["! touch shell", "!! touch shell", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.commands)

    monkeypatch.setattr(chat, "new_prompt", Script)
    await chat.chat(host)
    assert capsys.readouterr().out.count("当前工具权限禁止执行命令") == 2
    assert not Path("shell").exists()

    async def model(messages, *args, **kwargs):
        if messages[-1]["role"] == "user":
            yield StreamEvent("tool_call", tool_call_id="blocked", tool_name="write",
                              tool_args_raw='{"path":"changed","content":"x"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    state = await app.run_task("probe", host)
    assert state.finished and state.messages[2]["tool_call_id"] == "blocked"
    assert not Path("changed").exists()


async def test_review_preserves_disabled_search(host):
    assert host.discovery_tools is False
    agent = await AgentBuilder.build(replace(host, preset="review"))
    async with agent.turn([]) as caps:
        assert caps.registry.names() == ["read"]


async def test_failed_required_registration_does_not_append(host):
    (Path.home() / ".coding-agent/presets/mine.toml").write_text('enabled_plugins=["guard"]')
    entry = Path.home() / ".coding-agent/plugins/guard"
    entry.parent.mkdir()
    entry.with_suffix(".json").write_text(json.dumps(dict(id="guard", version="1", api_version=1)))
    entry.with_suffix(".py").write_text("""
from pathlib import Path
def register(ctx):
    if Path("offline").exists():
        raise RuntimeError()
""")
    config = replace(host, trust_project_extensions=True, plugin_grants={"user:guard": ()})
    session = AgentSession(config, preset="mine")
    assert (await session.submit("first")).finished
    Path("offline").touch()
    log = SessionStore(config.session_dir)._path(session.session_id)
    before = log.read_bytes()
    with pytest.raises(ValueError, match="必需插件"):
        await AgentSession(config, session_id=session.session_id).submit("second")
    assert log.read_bytes() == before
