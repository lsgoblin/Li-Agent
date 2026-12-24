"""编程应用的默认工具集；执行逻辑仍待实现。"""

import json

from coding_agent.harness.tool_registry import build_default_registry


def test_registry_has_core_tools() -> None:
    registry = build_default_registry()
    assert set(registry.names()) == {"read", "edit", "bash", "write"}


def test_tool_schemas_are_json_serializable() -> None:
    registry = build_default_registry()
    payload = json.dumps(registry.schemas())
    assert '"read"' in payload and '"edit"' in payload and '"bash"' in payload
