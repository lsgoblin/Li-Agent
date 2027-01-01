"""Trusted declarations, on-demand loading, and protocol parity without real requests."""

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import coding_agent
from coding_agent.plugin_runtime.inventory import PACKAGES
from coding_agent.plugin_runtime.providers import ModelTarget
from coding_agent.harness.services import profile_plan
from coding_agent.plugin_runtime.official import Installed
from coding_agent.plugin_runtime.services import installed_services, resolve
from coding_agent.plugin_runtime.profile import HarnessProfile


@pytest.mark.parametrize("protocol", ["openai", "responses", "anthropic", "gemini"])
def test_protocol_contract(protocol):
    name = "model." + protocol
    adapter = profile_plan(HarnessProfile(), name).static()[name]
    target = ModelTarget(protocol, "unused", "http://localhost:1", "sample", "test/sample", "medium", 251)
    transports = {key: lambda: None for key in ("openai", "responses", "native")}
    bound = adapter.bind(target, transports)
    expected = dict(api_key="unused", base_url="http://localhost:1", model="sample", max_tokens=251)
    if protocol in ("openai", "responses"):
        expected.update(reasoning_effort="medium")
        assert adapter.efforts is not None and bound.func is transports[protocol]
    else:
        expected.update(protocol=protocol)
        assert adapter.efforts is None and bound.func is transports["native"]
    if protocol != "openai":
        expected.update(scope="test/sample")
    assert bound.keywords == expected and callable(adapter.catalog)
    adapter.validate_history([dict(role="user", content="sample")], target)
    with pytest.raises(ValueError):
        adapter.validate_history([dict(role="tool", tool_call_id="unknown", content="test")], target)


def test_invalid_contract_never_imports_candidate(monkeypatch):
    item = PACKAGES["builtin.context.default"]
    bad = replace(item, manifest=replace(item.manifest, requires=("context.policy@2",)))
    monkeypatch.setattr(Installed, "load", lambda _: pytest.fail("invalid contract imported"))
    with pytest.raises(ValueError, match="context → context.policy@2"):
        resolve(HarnessProfile(), installed_services([bad]), "context")


def test_uninstalled_optional_service_does_not_block_the_owner():
    tools = PACKAGES["builtin.tools.default"]
    item = replace(tools, manifest=replace(tools.manifest, optional=("unused@2",)))
    plan = resolve(HarnessProfile(), installed_services([item]), "tools")
    assert plan.sources == {"tools": "builtin.tools.default"}


def test_batch_registration_checks_all_outputs_and_revokes_context(monkeypatch):
    handles = []

    def register(ctx):
        handles.append(ctx.services.register)
        ctx.services.register("unexpected", lambda _: pytest.fail("invalid provider invoked"))

    monkeypatch.setattr(Installed, "load", lambda _: register)
    plan = profile_plan(HarnessProfile(), "tools")
    with pytest.raises(ValueError, match="注册服务与清单不符"):
        plan.static()
    with pytest.raises(ValueError, match="结束注册"):
        handles[0]("tools", lambda _: None)


def test_fresh_install_without_model_and_with_alternative_loop(tmp_path):
    """Exercise actual on-disk removal and installation with an isolated import path."""
    source = Path(coding_agent.__file__).resolve().parent
    copy = tmp_path / "coding_agent"
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__"))
    plugins = copy / "plugins"
    shutil.rmtree(plugins / "model/openai")
    other = plugins / "loop/alternate"
    shutil.copytree(plugins / "loop/default", other)
    manifest = other / "plugin.toml"
    manifest.write_text(manifest.read_text().replace("builtin.loop.default", "builtin.loop.alternate"))
    (other / "plugin.py").write_text(
        'def register(ctx):\n    ctx.services.register("loop", lambda _: lambda run: ("alternate", run))\n')
    catalog = plugins / "catalog.toml"
    catalog.write_text(catalog.read_text().replace('"builtin.loop.default"',
                                                  '"builtin.loop.default", "builtin.loop.alternate"', 1))
    code = """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import coding_agent
from coding_agent.harness.services import profile_plan
from coding_agent.plugin_runtime.profile import HarnessProfile

assert Path(coding_agent.__file__).parent.parent == Path(sys.argv[1])
profile = HarnessProfile(bindings=(("loop", "builtin.loop.alternate"),))
plan = profile_plan(profile, "loop", "session_store")
prefix = "coding_agent.plugins."
assert not any(k.startswith(prefix) for k in sys.modules)
try:
    profile_plan(profile, "model.openai")
except ValueError as exc:
    assert "model.openai" in str(exc)
else:
    raise AssertionError("missing model selected")
values = plan.static()
assert values["loop"]("run") == ("alternate", "run")
store = values["session_store"]("sessions")
sid = store.new_session("hello", workspace=sys.argv[1])
assert store.load(sid).session_id == sid
assert {k for k in sys.modules if k.startswith(prefix) and k.endswith(".plugin")} == {
    prefix + "loop.alternate.plugin", prefix + "session.disk.plugin",
}
"""
    subprocess.run([sys.executable, "-I", "-c", code, str(tmp_path)], cwd=tmp_path, check=True, timeout=20)
