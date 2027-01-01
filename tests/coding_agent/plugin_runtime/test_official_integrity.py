"""Discovery pins exact source bytes. A cached declaration never authorizes a changed package."""

from dataclasses import replace
import os
import sys
from pathlib import Path

import pytest

from coding_agent.plugin_runtime import manifest, official


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    # The in-memory parent packages from another installation correctly conflict with a fixture.
    for name in ("coding_agent.plugins", "coding_agent.plugins.model", "coding_agent.plugins.model.adapters"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    key = "builtin.model.sample"
    root = tmp_path.resolve() / "plugins"
    package = root / "model" / "sample"
    package.mkdir(parents=True)
    raw = (manifest.ROOT / "model/openai/plugin.toml").read_bytes()
    (package / "plugin.toml").write_bytes(raw.replace(b"builtin.model.openai", key.encode()) + b"\n#A\n")
    (package / "plugin.py").write_text("#test")
    (package / "worker.py").write_text("#test")
    (root / "model/adapters.py").write_text("#test")
    for path in (package, package.parent, root):
        (path / "__init__.py").write_bytes(b" ")
    (root / "catalog.toml").write_text(f'plugins = []\nservices = ["{key}"]')
    monkeypatch.setattr(manifest, "INSTALL", root.parent)
    monkeypatch.setattr(manifest, "ROOT", root)
    monkeypatch.setattr(official, "ROOT", root)
    items, issues = official.installed()
    assert not issues
    item = items[key]
    item.check()
    return item, package


def test_checks_use_the_original_parsed_bytes(candidate, monkeypatch):
    item, _ = candidate
    with monkeypatch.context() as m:
        m.setattr(official.tomllib, "loads", lambda *_: pytest.fail("manifest parsed again"))
        m.setattr(Path, "resolve", lambda *_a, **_k: pytest.fail("path resolved again"))
        item.check()
    for forged in (official.Installed(item.manifest, item.fingerprint),
                   replace(item, fingerprint=b""),
                   replace(item, manifest=replace(item.manifest)),
                   replace(item, manifest=replace(item.manifest, explicit=True))):
        with pytest.raises(ValueError, match="已变化"):
            forged.check()


@pytest.mark.parametrize("target", [
    "plugin.py", "plugin.toml", "worker.py", "../adapters.py",
    "__init__.py", "../__init__.py", "../../__init__.py",
])
def test_content_is_checked_even_when_metadata_matches(candidate, target):
    item, package = candidate
    path = package / target
    before = path.stat()
    data = path.read_bytes()
    changed = data.replace(b"#A", b"#B") if target == "plugin.toml" else b"!" + data[1:]
    assert len(data) == len(changed) and changed != data
    path.write_bytes(changed)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="已变化"):
        item.check()


@pytest.mark.parametrize("target", ["plugin.py", "plugin.toml", "worker.py", "__init__.py"])
def test_file_replaced_with_byte_identical_copy(candidate, target):
    item, package = candidate
    path = package / target
    other = package / "replacement"
    other.write_bytes(path.read_bytes())
    other.replace(path)
    with pytest.raises(ValueError, match="已变化"):
        item.check()


@pytest.mark.parametrize("target", ["file", "package", "group", "root"])
def test_link_to_original_still_rejected(candidate, target):
    item, package = candidate
    path = {"file": package / "plugin.toml", "package": package, "group": package.parent,
            "root": package.parents[1]}[target]
    actual = path.with_name("_original")
    path.rename(actual)
    path.symlink_to(actual, target_is_directory=actual.is_dir())
    with pytest.raises(ValueError, match="已变化"):
        item.check()


def test_new_python_sibling_rejected_but_bytecode_cache_ignored(candidate):
    item, package = candidate
    (package / "__pycache__").mkdir()
    item.check()
    (package / "shadow.py").touch()
    with pytest.raises(ValueError, match="已变化"):
        item.check()


def test_post_import_check_catches_replacement_during_load(candidate, monkeypatch):
    item, package = candidate

    def load(name):
        (package / "worker.py").write_text("#swap")
        return type("Module", (), {"__file__": str(package / "plugin.py")})

    monkeypatch.setattr(official, "import_module", load)
    with pytest.raises(ValueError, match="已变化"):
        item.module()


def test_empty_initializer_must_stay_empty(candidate):
    item, package = candidate
    init = package / "__init__.py"
    init.write_bytes(b"")
    items, issues = official.installed()
    assert not issues
    verified = items[item.descriptor.id]
    verified.check()
    init.write_bytes(b"#")
    with pytest.raises(ValueError, match="已变化"):
        verified.check()
