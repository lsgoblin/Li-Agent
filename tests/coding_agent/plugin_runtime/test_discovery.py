import json
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.harness.builder import AgentBuilder
from coding_agent.host.catalog import BUILTINS


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    config = Config(api_key="hidden", base_url="local", model="test", workspace=str(root),
                    trust_project_extensions=True, plugin_grants={"project:demo": (), "user:demo": ()})
    return root, home, config


def plugin(base, source, *, directory=False, **metadata):
    folder = base / ".coding-agent/plugins"
    entry = folder / ("demo/plugin.py" if directory else "demo.py")
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.with_suffix(".json").write_text(json.dumps({"id": "demo", "version": "1", "api_version": 1, **metadata}))
    entry.write_text(source)
    return entry


@pytest.mark.parametrize("user,directory", [(False, False), (True, True)])
async def test_static_selection_and_host_load(workspace, user, directory):
    root, home, config = workspace
    marker = root / "marker"
    plugin(home if user else root, f"""from pathlib import Path
def register(ctx):
    Path({str(marker)!r}).write_text(ctx.descriptor.source.value)
""", directory=directory)
    assert "builtin.shell" in {d.id for d in BUILTINS}
    for options in (dict(enabled_plugins=()), dict(preset_plugins=()), dict(disabled_plugins=("demo",)),
                    dict(plugin_grants={}), dict(trust_project_extensions=False)):
        agent = await AgentBuilder.build(replace(config, **options))
        async with agent.turn([]):
            assert not marker.exists()
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert marker.read_text() == ("user" if user else "project")
        assert "demo" in caps.extensions.plugins


@pytest.mark.parametrize("case", ["duplicate", "bad", "link", "capability", "package"])
async def test_invalid_or_unauthorized_never_imports(workspace, case):
    root, home, config = workspace
    marker = root / "executed"
    source = f"from pathlib import Path\nPath({str(marker)!r}).touch()"
    entry = plugin(root, source, capabilities=["tools"] if case == "capability" else [])
    if case == "duplicate":
        plugin(home, source)
    elif case == "package":
        plugin(root, source, id="package.p-demo")
    elif case == "bad":
        entry.with_suffix(".json").write_text("{")
    elif case == "link":
        outside = root / "outside.py"
        entry.rename(outside)
        entry.symlink_to(outside)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert any(d.kind == "warning" for d in caps.diagnostics)
        assert not marker.exists()
