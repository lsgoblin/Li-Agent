"""工具迁移后的依赖方向、注册顺序和权限边界。"""

import subprocess
import sys

import pytest

from coding_agent.host.config import Config
from coding_agent.host.tool_registry import build_default_registry


def test_shared_execution_loads_without_plugins():
    subprocess.run([sys.executable, "-c", """
import sys
from coding_agent.host import file_access, output_accumulator
from coding_agent.host.shell import execution, local_bash
assert not any(name.startswith(("coding_agent.host.catalog", "coding_agent.host.lifecycle", "coding_agent.plugins")) for name in sys.modules)
"""], check=True)


@pytest.mark.parametrize(("disabled", "expected"), [
    ("filesystem", ["bash", "grep", "find", "ls"]),
    ("shell", ["read", "read_image", "edit", "write", "grep", "find", "ls"]),
    ("search", ["read", "read_image", "edit", "bash", "write"]),
])
def test_disabled_plugin_removes_tools_and_schemas(disabled, expected):
    config = Config("dummy", "https://example.invalid", "m", image_models=("m",),
                    disabled_plugins=("builtin." + disabled,))
    registry = build_default_registry(config=config, discovery_tools=True)
    assert registry.names() == expected
    assert [schema["function"]["name"] for schema in registry.schemas()] == expected


async def test_host_fields_cannot_be_supplied_by_model(tmp_path):
    config = Config("dummy", "https://example.invalid", "m", image_models=("m",))
    registry = build_default_registry(str(tmp_path), config=config, discovery_tools=True)
    for name in ("read", "read_image", "write", "edit", "grep", "find", "ls"):
        result = await registry.get(name).execute(full_access=True)
        assert not result.ok and "未授权字段" in result.content
    for key in ("permissions", "approval_policy", "approved_command", "_context", "project_only", "options"):
        result = await registry.get("bash").execute(command="echo rejected", **{key: True})
        assert not result.ok and "未授权字段" in result.content


def test_legacy_exports_are_canonical_objects():
    from coding_agent.host import tools
    from coding_agent.host.shell.bash_options import BashOptions
    from coding_agent.host.shell.local_bash import create_local_bash_operations
    from coding_agent.plugins.shell.bash import create_bash_tool

    assert tools.build_default_registry is build_default_registry
    assert tools.create_bash_tool is create_bash_tool
    assert tools.BashOptions is BashOptions
    assert tools.create_local_bash_operations is create_local_bash_operations


async def test_independent_plugins_share_factory_only():
    from agent_core.tools import ToolRegistry
    from coding_agent.plugin_runtime import (
        API_VERSION, PluginContext, PluginDescriptor, PluginSource, register_plugins,
    )
    from coding_agent.plugin_runtime.registry import Registration
    from coding_agent.plugins.todo.tools import create_todo_tool

    registries = {}

    def context(descriptor):
        registry = registries[descriptor.id] = ToolRegistry()
        return PluginContext(descriptor, tools=Registration(registry.register))

    def entry(name):
        tasks = []

        def storage(*, value=None, default=None):
            if value is not None:
                tasks[:] = value
            return tasks

        def register(ctx):
            ctx.tools.register(create_todo_tool(storage))

        descriptor = PluginDescriptor(id=name, source=PluginSource.USER, version="1",
                                      api_version=API_VERSION, capabilities=("tools",))
        return descriptor, register

    register_plugins([entry("first"), entry("second")], context_factory=context)
    first, second = (registry.get("todo") for registry in registries.values())
    assert (await first.execute(items=[{"task": "one", "status": "done"}])).ok
    assert (await second.execute()).content == "暂无任务"
    assert (await first.execute()).content == "[done] one"
    first.parameters["properties"].clear()
    assert "items" in second.parameters["properties"]
    with pytest.raises(ValueError, match="重名"):
        registries["first"].register(second)
