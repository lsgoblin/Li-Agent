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
    assert {"agent_ai", "agent_core", "coding_agent.app"} <= files.keys()
    imports = {}
    for name, path in files.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        targets = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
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
    ("coding_agent.tools", ("coding_agent.app", "coding_agent.builtin", "coding_agent.harness",
                            "coding_agent.plugin_runtime", "coding_agent.features", "coding_agent.cli")),
    ("coding_agent.features", ("coding_agent.app", "coding_agent.builtin", "coding_agent.harness",
                               "coding_agent.plugin_runtime", "coding_agent.tools", "coding_agent.cli")),
    ("coding_agent.harness", ("coding_agent.app", "coding_agent.cli", "coding_agent.sdk")),
    ("coding_agent.plugin_runtime", ("coding_agent.app", "coding_agent.cli", "coding_agent.features")),
])
def test_dependency_direction(graph, package, forbidden):
    modules = [name for name in graph if name == package or name.startswith(package + ".")]
    assert modules
    for name in modules:
        for target in reachable(graph, name):
            assert not any(target == root or target.startswith(root + ".") for root in forbidden), (name, target)


def test_no_cycle_through_composition_or_plugin_loading(graph):
    for name in graph:
        if name.startswith(("coding_agent.plugin_runtime.", "coding_agent.harness.", "coding_agent.builtin.",
                            "coding_agent.features.", "coding_agent.core.extensions")):
            assert name not in reachable(graph, name), name


def test_session_storage_and_replay_do_not_load_plugins(graph):
    forbidden = ("coding_agent.builtin", "coding_agent.plugin_runtime", "coding_agent.harness",
                 "coding_agent.features", "coding_agent.app", "coding_agent.cli")
    for module in ("session", "memory_session", "session_log", "security_log", "session_scope"):
        source = "coding_agent.core." + module
        for target in reachable(graph, source):
            assert not any(target == name or target.startswith(name + ".") for name in forbidden), (source, target)
    replay_dependencies = reachable(graph, "coding_agent.core.session_log")
    assert not replay_dependencies & {"coding_agent.core.session", "coding_agent.core.memory_session"}


def test_static_discovery_and_registration_do_not_load_implementations(graph):
    for name in ("coding_agent.plugin_runtime.discovery", "coding_agent.plugin_runtime.loader",
                 "coding_agent.builtin.registry", "coding_agent.builtin.policy"):
        for target in reachable(graph, name):
            assert not target.startswith(("coding_agent.tools.", "coding_agent.builtin.contributions",
                                          "coding_agent.core.extensions")), (name, target)


def test_features_use_public_entry_points(graph):
    for source, imports in graph.items():
        for target in imports:
            if not target.startswith("coding_agent.features."):
                continue
            feature = ".".join(target.split(".")[:3])
            if source == feature or source.startswith(feature + "."):
                continue
            assert not source.startswith("coding_agent.features."), (source, target)
            assert target == feature, (source, target)


def test_private_plugin_modules_have_one_owner(graph):
    prefix = "coding_agent.plugins."
    assert any(name.startswith(prefix) for name in graph)
    for name, imports in graph.items():
        for target in imports:
            if target.startswith(prefix):
                owner = ".".join(target.split(".")[:3])
                assert name == owner or name.startswith(owner + "."), (name, target)
