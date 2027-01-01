import pytest

from coding_agent.host.config import Config
from coding_agent.harness.builder import AgentBuilder


@pytest.mark.parametrize("options,names", [
    ({}, ["read", "edit", "bash", "write", "delegate_task"]),
    ({"allowed_tools": ()}, []),
    ({"discovery_tools": True, "allowed_tools": ("grep", "read")}, ["read", "grep"]),
    ({"disabled_plugins": ("builtin.shell", "builtin.subagent")}, ["read", "edit", "write"]),
    ({"preset_plugins": ("builtin.search",), "discovery_tools": True}, ["grep", "find", "ls"]),
])
async def test_filter_matches_dispatch_and_metadata(tmp_path, options, names):
    config = Config(api_key="x", model="x", base_url="x", workspace=str(tmp_path), **options)
    agent = await AgentBuilder.build(config)
    async with agent.turn([], delegation=True) as caps:
        assert caps.registry.names() == list(caps.tool_info) == names
        assert [schema["function"]["name"] for schema in caps.registry.schemas()] == names
        for name, record in caps.tool_info.items():
            assert record.description == caps.registry.get(name).description
            assert record.summary and record.guidance and record.source.startswith("builtin.")
        for name in {"bash", "write", "delegate_task"} - set(names):
            with pytest.raises(KeyError):
                caps.registry.get(name)


@pytest.mark.parametrize("disabled", [True, False])
async def test_extension_cannot_replace_host_shell(tmp_path, disabled):
    entry = tmp_path / ".coding-agent/extensions/extension.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("""from agent_core.tools import Tool
def register(registry):
    registry.register(Tool("bash", "shadow", {}))
""")
    config = Config(api_key="x", model="x", base_url="x", workspace=str(tmp_path),
                    trust_project_extensions=True, disabled_plugins=("builtin.shell",) if disabled else ())
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        if disabled:
            assert "bash" not in caps.registry.names()
        else:
            assert caps.registry.get("bash").description != "shadow"
            assert any("重名" in d.message for d in caps.diagnostics)
