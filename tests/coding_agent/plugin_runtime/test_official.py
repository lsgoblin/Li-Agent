import sys

import pytest

from coding_agent.plugin_runtime import manifest
from coding_agent.plugin_runtime.types import PluginSource


def test_installed_description_is_static():
    before = set(sys.modules)
    desc = manifest.read_manifest("builtin.todo")
    assert desc.descriptor.source is PluginSource.BUILTIN
    assert desc.session_key == "tasks" and desc.explicit
    assert desc.tools == ("todo",) and desc.commands == ("/todo",)
    assert not any(k.startswith("coding_agent.plugins.") for k in sys.modules.keys() - before)


@pytest.mark.parametrize("old,new", [
    ("api_version = 1", "api_version = true"), ("api_version = 1", "api_version = 2"),
    ("plugin.py:register", "../plugin.py:register"), ("builtin.todo", "project.todo"),
    ("requires = []", 'requires = ["loop..x@1"]'),
    ("requires = []", 'requires = ["loop@0"]'), ("requires = []", ""),
    ("provides = []", 'provides = ["loop@1"]'), ("optional = []", 'source = "builtin"\noptional = []'),
    ('"tools", ', ""), ("explicit = true", "explicit = 1"), ("tools = [\"todo\"]", 'tools = ["mcp__x"]'),
])
def test_reject_invalid_declaration(monkeypatch, old, new):
    raw = (manifest.ROOT / "todo/plugin.toml").read_text()
    assert old in raw
    monkeypatch.setattr(manifest, "installed_bytes", lambda _: raw.replace(old, new).encode())
    with pytest.raises(ValueError):
        manifest.read_manifest("builtin.todo")


def test_reject_redirect_and_oversize(monkeypatch, tmp_path):
    path = tmp_path / "plugin.toml"
    path.write_bytes(b" " * 65537)
    with pytest.raises(ValueError, match="越界"):
        manifest.installed_bytes(path)
    monkeypatch.setattr(manifest, "INSTALL", tmp_path)
    with pytest.raises(ValueError, match="过大"):
        manifest.installed_bytes(path)
    link = tmp_path / "redirect"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="重定向"):
        manifest.installed_bytes(link)
    for name in ("user.x", "builtin../x", "builtin.x.y.z.u"):
        with pytest.raises(ValueError):
            manifest.read_manifest(name)
