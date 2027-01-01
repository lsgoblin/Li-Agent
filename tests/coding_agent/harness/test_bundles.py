"""Data-only bundles, legacy selection and actual effective permissions."""

from dataclasses import replace
from pathlib import Path
import shutil

import pytest
from typer.testing import CliRunner

from coding_agent.plugin_runtime import composition
from coding_agent.plugin_runtime.inventory import PACKAGES
from coding_agent.host.policy import selected
from coding_agent.host import main
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.command_index import visible_commands
from coding_agent.plugins.entry.rpc.rpc import RpcServer
from coding_agent.sdk import AgentSession
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import apply_preset, session_binding
from coding_agent.host.services import open_store, plan, profile_plan
from coding_agent.plugin_runtime.profile import HarnessProfile, Service
from coding_agent.host.profiles import read_profile


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(work)
    return Config(workspace=str(work), base_url="http://127.0.0.1:1", api_key="unused", model="unused")


@pytest.fixture
def bundles(tmp_path, monkeypatch):
    base = tmp_path / "installed"
    (base / "plugins").mkdir(parents=True)
    shutil.copy(composition.BASE / "plugins/catalog.toml", base / "plugins")
    shutil.copytree(composition.BASE / "bundles", base / "bundles")
    monkeypatch.setattr(composition, "BASE", base)
    return base / "bundles"


async def test_reader_recipe_preserves_minimal_history_and_stays_in_memory(isolated):
    profile = read_profile("reader")
    config = replace(isolated, harness=profile)
    assert config.preset == "minimal"
    legacy = apply_preset(replace(isolated, preset="minimal"))
    assert apply_preset(config, session_binding(legacy)).preset_digest == legacy.preset_digest
    assert isinstance(open_store(config), MemorySessionStore)
    assert not {"/skills", "/prompts", "/mcp", "/subagents"} & visible_commands(config).keys()
    sdk = AgentSession(config)
    rpc = RpcServer(config)
    assert sdk.session_id is rpc.session_id is None
    for actual in (sdk._config, rpc.config):
        assert apply_preset(actual).preset_digest == legacy.preset_digest
        assert isinstance(open_store(actual), MemorySessionStore)
    builder = await AgentBuilder.build(config)
    async with builder.turn([], activate=False) as caps:
        assert tuple(caps.registry.names()) == ("read",)
    output = CliRunner().invoke(main.app, ["--profile", "reader", "services"])
    assert output.exit_code == 0 and "builtin.filesystem ← reader" in output.stdout
    assert "loop = builtin.loop.serial" in output.stdout


async def test_share_order_and_intersection(bundles, isolated):
    (bundles / "left.toml").write_text('includes=["reader"]\nplugins=["builtin.todo"]')
    (bundles / "right.toml").write_text('includes=["reader"]\nplugins=["builtin.shell"]')
    (bundles / "root.toml").write_text('includes=["base","left","right"]\nplugins=["builtin.memory"]')
    profile = HarnessProfile(bundles=("root",))
    mount = next(m for m in profile.mounts if m.plugin_id == "builtin.filesystem")
    assert mount.paths == (("root", "left", "reader"), ("root", "right", "reader"))
    config = replace(isolated, harness=profile, disabled_plugins=("builtin.shell",))
    for key in ("builtin.memory", "builtin.shell", "builtin.todo", "builtin.search", "project.custom"):
        assert not selected(config, key)
    builder = await AgentBuilder.build(config)
    async with builder.turn([], activate=False) as caps:
        assert tuple(caps.registry.names()).count("read") == 1
        assert not set(caps.registry.names()) & {"todo", "bash", "memory"}
    assert len(profile_plan(profile, "loop", "loop").ordered) == 1


def test_services_do_not_escape_mount_or_disabled_set(isolated):
    config = replace(isolated, harness=HarnessProfile(bundles=("reader",)))
    with pytest.raises(ValueError, match="session_store"):
        open_store(config, temporary=True)
    with pytest.raises(ValueError, match="loop"):
        plan(config, "loop")
    config = replace(isolated, disabled_plugins=("builtin.session.memory",))
    with pytest.raises(ValueError, match="session_store"):
        open_store(config, temporary=True)


@pytest.mark.parametrize(("spec", "message"), [
    ('includes=["b"]', "a → b → a"),
    ('includes=["absent"]', "a → absent"),
    ('plugins=["builtin.absent"]', "a → builtin.absent"),
    ('plugins=["../escape"]', "无效"),
    ('entry="bad"', "未知组合字段"),
    ('plugins=["builtin.todo"' + ',"builtin.todo"' * 4096 + "]", "超限"),
])
def test_invalid_graph_reports_route(bundles, spec, message):
    (bundles / "a.toml").write_text(spec)
    (bundles / "b.toml").write_text('includes=["a"]')
    with pytest.raises(ValueError, match=message):
        HarnessProfile(bundles=("a",))


def test_redirect_missing_package_and_user_profile_precedence(bundles, isolated, monkeypatch):
    (bundles / "escape.toml").symlink_to(bundles / "reader.toml")
    with pytest.raises(ValueError, match="重定向"):
        HarnessProfile(bundles=("escape",))
    (Path.home() / ".coding-agent/profiles.toml").write_text('[profile.reader]\nbundles=["reader"]')
    profile = read_profile("reader")
    assert profile.preset is None
    monkeypatch.delitem(PACKAGES, "builtin.filesystem")
    with pytest.raises(ValueError, match="reader → builtin.filesystem"):
        apply_preset(replace(isolated, harness=profile))


def test_new_service_version_is_bound_to_the_session(isolated, monkeypatch):
    old = session_binding(apply_preset(isolated))
    key = "builtin.tools.default"
    item = PACKAGES[key]
    manifest = replace(item.manifest, descriptor=replace(item.descriptor, version="2.0.0"))
    monkeypatch.setitem(PACKAGES, key, replace(item, manifest=manifest))
    with pytest.raises(ValueError, match="已变化"):
        apply_preset(isolated, old)


async def test_explicit_order_and_disabled_required_service(bundles, isolated):
    (bundles / "ordered.toml").write_text(
        'includes=["base"]\nplugins=["builtin.shell","builtin.filesystem","builtin.shell"]')
    profile = HarnessProfile(bundles=("ordered",))
    config = replace(isolated, harness=profile)
    builder = await AgentBuilder.build(config)
    async with builder.turn([], activate=False) as caps:
        assert tuple(caps.registry.names()) == ("bash", "read", "edit", "write")
    with pytest.raises(ValueError, match="context → "):
        plan(replace(config, disabled_plugins=("builtin.context.summary",)), "context")


def test_explicitly_disabled_host_service_cannot_be_selected(isolated):
    service = Service("example.custom", "tools", lambda _: pytest.fail("disabled service activated"))
    profile = HarnessProfile(providers=(service,), bindings=(("tools", service.plugin_id),), bundles=("reader",))
    config = replace(isolated, harness=profile, disabled_plugins=(service.plugin_id,))
    with pytest.raises(ValueError, match="服务不可用.*example.custom"):
        plan(config, "tools")
