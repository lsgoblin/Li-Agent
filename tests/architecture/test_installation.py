"""Probe the import system in new interpreters, before any candidate can run."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from coding_agent.plugin_runtime.installation import INSTALL


@pytest.fixture
def application(tmp_path):
    copy = tmp_path / "app" / "coding_agent"
    for source in (INSTALL, INSTALL.parent / "agent_core", INSTALL.parent / "agent_ai"):
        shutil.copytree(source, copy.parent / source.name, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


def probe(app, code):
    # No site-packages or editable .pth can supply missing code to these probes.
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", """
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd() / "app"))
""" + code], cwd=app.parent.parent, check=True, timeout=20)
    assert not (app.parent.parent / "executed").exists()


MARKER = 'from pathlib import Path\nPath("executed").touch()\n'


def test_duplicate_search_path_to_same_installation(application):
    probe(application, """
sys.path.insert(0, sys.path[0])
from coding_agent.plugin_runtime.official import installed
packages, errors = installed()
assert not errors and "builtin.todo" in packages
""")


@pytest.mark.parametrize("late", [False, True])
def test_missing_plugin_never_uses_another_namespace_location(application, late):
    other = application.parent.parent / "other/coding_agent/plugins"
    other.mkdir(parents=True)
    shutil.move(application / "plugins/todo", other / "todo")
    (other / "__init__.py").write_text(MARKER)
    (other / "todo/plugin.py").write_text(MARKER)
    probe(application, f"""
if {late}:
    from coding_agent.plugin_runtime.official import installed
    assert "builtin.todo" not in installed()[0]
sys.path.insert(0, str(Path.cwd() / "other"))
try:
    from coding_agent.plugin_runtime.official import installed
    installed()
except ValueError as exc:
    assert "来源冲突" in str(exc)
else:
    raise AssertionError("mixed namespace")
""")


@pytest.mark.parametrize("part", ["plugins", "plugins.todo", "plugins.todo.plugin", "plugins.todo.tools"])
def test_foreign_preloaded_module_blocks_initialization(application, part):
    (application / "plugins/todo/plugin.py").write_text(MARKER)
    probe(application, f"""
from importlib.util import module_from_spec, spec_from_file_location
from coding_agent.plugin_runtime.official import installed
item = installed()[0]["builtin.todo"]
name = "coding_agent.{part}"
sys.modules[name] = module_from_spec(spec_from_file_location(name, "other.py"))
try:
    item.module()
except ValueError as exc:
    assert "来源" in str(exc)
else:
    raise AssertionError(name)
""")


def test_parent_search_path_replaced_after_discovery(application):
    other = application.parent.parent / "other/todo"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text(MARKER)
    probe(application, """
import coding_agent.plugins
from coding_agent.plugin_runtime.official import installed
item = installed()[0]["builtin.todo"]
coding_agent.plugins.__path__.insert(0, str(Path.cwd() / "other"))
try:
    item.module()
except ValueError as exc:
    assert "来源" in str(exc)
else:
    raise AssertionError("changed package path")
""")


@pytest.mark.parametrize("case", ["manifest", "link", "shadow"])
def test_invalid_candidate_never_runs(application, case):
    plugin = application / "plugins/todo"
    (plugin / "plugin.py").write_text(MARKER)
    if case == "manifest":
        (plugin / "plugin.toml").write_text("invalid")
    elif case == "link":
        target = plugin.with_name("moved")
        plugin.rename(target)
        plugin.symlink_to(target, target_is_directory=True)
    else:
        # Python resolves plugin/__init__.py before plugin.py.
        (plugin / "plugin").mkdir()
        (plugin / "plugin/__init__.py").write_text(MARKER)
    probe(application, f"""
from coding_agent.plugin_runtime.official import installed
packages, issues = installed()
if {case!r} == "shadow":
    try:
        packages["builtin.todo"].module()
    except ValueError as exc:
        assert "来源" in str(exc)
    else:
        raise AssertionError("shadow activated")
else:
    assert "builtin.todo" in issues and "builtin.todo" not in packages
""")


@pytest.mark.parametrize("case", ["single", "mixed", "old"])
def test_preflight_checks_search_order_without_executing(application, case):
    check = Path(__file__).resolve().parents[2] / "scripts/check_installation.py"
    if case != "single":
        other = application.parent.parent / "other/coding_agent"
        other.mkdir(parents=True)
        if case == "old":
            (other / "__init__.py").write_text(MARKER)
    probe(application, f"""
import runpy
sys.path.append(str(Path.cwd() / "other"))
try:
    runpy.run_path({str(check)!r}, run_name="__main__")
except SystemExit as exc:
    assert {case!r} != "single"
    assert ("旧版" if {case!r} == "old" else "来源冲突") in str(exc)
else:
    assert {case!r} == "single"
assert "coding_agent" not in sys.modules
""")


@pytest.mark.parametrize("entry", ["sdk", "__main__"])
def test_reject_mixed_roots_before_loading_another_framework(application, entry):
    for name in ("host", "plugin_runtime"):
        other = application.parent.parent / "other/coding_agent" / name
        other.mkdir(parents=True)
        (other / "__init__.py").write_text(MARKER)
    probe(application, f"""
from importlib import import_module
sys.path.insert(0, str(Path.cwd() / "other"))
try:
    import_module("coding_agent.{entry}")
except ValueError as exc:
    assert "来源冲突" in str(exc)
else:
    raise AssertionError("entry accepted a different installation")
""")
