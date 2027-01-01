"""检查源码导入，包括函数内的相对导入。动态插件另外用运行测试覆盖。"""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def graph():
    root = Path(__file__).resolve().parents[2] / "src"
    files = {
        ".".join(path.relative_to(root).with_suffix("").parts).removesuffix(".__init__"): path
        for path in root.rglob("*.py")
    }
    assert {"agent_ai", "agent_core", "coding_agent.sdk", "coding_agent.__main__",
            "coding_agent.plugin_runtime.official", "coding_agent.plugins.entry.rpc.plugin"} <= files.keys()
    assert {"coding_agent.host.requests", "coding_agent.host.permissions", "coding_agent.plugin_runtime.batch"} <= files.keys()
    assert {"coding_agent.host.runtime", "coding_agent.host.lifecycle", "coding_agent.host.runner"} <= files.keys()
    assert {"coding_agent.host.main", "coding_agent.host.entry", "coding_agent.plugins.entry.terminal",
            "coding_agent.host.tools", "coding_agent.host.session.store", "coding_agent.plugin_runtime.installation",
            "coding_agent.host.prompt", "coding_agent.plugins.context.summary.strategy"} <= files.keys()
    imports = {}
    for name, path in files.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        targets = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                if getattr(node.func, "id", None) in {"__import__", "import_module"} or (
                        isinstance(node.func, ast.Attribute) and node.func.attr == "import_module"):
                    literal = node.args[0].value
                    if isinstance(literal, str):
                        targets.add(resolve_name(literal, package))
            if isinstance(node, ast.Import):
                targets.update(alias.name for alias in node.names)
            if isinstance(node, ast.ImportFrom):
                source = resolve_name("." * node.level + (node.module or ""), package)
                targets.add(source)
                targets.update(f"{source}.{alias.name}" for alias in node.names)
        imports[name] = (targets & files.keys()) - {name}
    return imports


def reachable(graph, name):
    visited = set()
    pending = list(graph[name])
    while pending:
        target = pending.pop()
        if target not in visited:
            visited.add(target)
            pending.extend(graph[target])
    return visited


@pytest.mark.parametrize("package,forbidden", [
    ("agent_ai", ("agent_core", "coding_agent")),
    ("agent_core", ("coding_agent",)),
    ("coding_agent.plugins.knowledge", ("coding_agent.host.runtime", "coding_agent.host.main")),
    ("coding_agent.host", ("coding_agent.sdk", "coding_agent.plugins")),
    ("coding_agent.plugin_runtime", ("coding_agent.host.runtime", "coding_agent.host.main", "coding_agent.plugins",
                                     "coding_agent.host")),
])
def test_dependency_direction(graph, package, forbidden):
    modules = [name for name in graph if name == package or name.startswith(package + ".")]
    assert modules
    for name in modules:
        for target in reachable(graph, name):
            assert not any(target == root or target.startswith(root + ".") for root in forbidden), (name, target)


def test_no_cycle_through_composition_or_plugin_loading(graph):
    for name in graph:
        if name.startswith(("coding_agent.plugin_runtime.", "coding_agent.host.",
                            "coding_agent.plugins.", "coding_agent.host.extensions")):
            assert name not in reachable(graph, name), name


def test_session_storage_and_replay_do_not_load_plugins(graph):
    forbidden = ("coding_agent.host.lifecycle", "coding_agent.plugin_runtime", "coding_agent.host.builder",
                 "coding_agent.plugins", "coding_agent.host.runtime", "coding_agent.host.main")
    for source in ("coding_agent.host.session.store", "coding_agent.plugins.session.memory.store",
                   "coding_agent.host.session.session_log", "coding_agent.host.session.security_log",
                   "coding_agent.host.session.session_scope"):
        for target in reachable(graph, source):
            assert not any(target == name or target.startswith(name + ".") for name in forbidden), (source, target)
    replay_dependencies = reachable(graph, "coding_agent.host.session.session_log")
    assert not replay_dependencies & {"coding_agent.host.session.store", "coding_agent.plugins.session.memory.store"}


def test_static_discovery_and_registration_do_not_load_implementations(graph):
    for name in ("coding_agent.plugin_runtime.discovery", "coding_agent.plugin_runtime.loader",
                 "coding_agent.host.catalog", "coding_agent.host.policy"):
        for target in reachable(graph, name):
            assert not target.startswith(("coding_agent.plugins.", "coding_agent.host.contributions",
                                          "coding_agent.host.extensions")), (name, target)


def test_retired_implementation_paths_have_no_importers():
    root = Path(__file__).resolve().parents[2] / "src"
    retired = {"tools", "features", "builtin", "harness", "cli", "core", "prompts",
               "config", "app", "composition", "profile"}
    app = root / "coding_agent"
    entries = {"host", "plugin_runtime", "plugins", "profiles", "bundles", "sdk.py", "__main__.py"}
    assert {p.name for p in app.iterdir() if p.name != "__pycache__"} == entries
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                package = ".".join(path.relative_to(root).parent.parts)
                target = resolve_name("." * node.level + (node.module or ""), package)
                names = [target, *(target + "." + alias.name for alias in node.names)]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for target in names:
                if target.startswith("coding_agent."):
                    assert target.split(".")[1] not in retired, (path, target)


def test_private_plugin_modules_have_one_owner(graph):
    root = Path(__file__).resolve().parents[2] / "src"
    owners = {".".join(path.parent.relative_to(root).parts)
              for path in (root / "coding_agent/plugins").rglob("plugin.toml")}
    assert "coding_agent.plugins.entry.rpc" in owners
    for owner in owners:
        assert owner + ".plugin" in graph
    for name, imports in graph.items():
        for target in imports:
            if not target.startswith("coding_agent.plugins."):
                continue
            owner = next((o for o in owners if target == o or target.startswith(o + ".")), None)
            if owner is None:
                if target == "coding_agent.plugins.entry" or target.startswith("coding_agent.plugins.entry."):
                    assert name.startswith("coding_agent.plugins.entry."), (name, target)
                    continue
                if target == "coding_agent.plugins.web_tools":
                    assert name in {"coding_agent.plugins." + key + ".plugin"
                                    for key in ("browser", "web_fetch", "web_search")}
                    continue
                # The four protocol factories share stateless adapter functions.
                assert name.startswith("coding_agent.plugins.model.") and target in {
                    "coding_agent.plugins.model", "coding_agent.plugins.model.adapters"}, (name, target)
            else:
                assert name == owner or name.startswith(owner + "."), (name, target)
