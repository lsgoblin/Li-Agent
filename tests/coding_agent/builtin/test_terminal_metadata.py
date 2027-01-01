"""Optional terminal help does not grant execution or release reserved names."""

from dataclasses import replace

import pytest

from coding_agent.host.command_index import COMMAND_NAMES, visible_commands
from coding_agent.host import catalog
from coding_agent.host.terminal_commands import HOST_COMMANDS
from coding_agent.plugin_runtime.manifest import directory, parse_manifest
from tests.coding_agent.harness.test_presets import host


def test_terminal_order_and_visibility(host, monkeypatch):
    names = list(visible_commands(host))
    for sequence in (["/plugins", "/mcp", "/tools"], ["/sessions", "/skills", "/prompts", "/image"],
                     ["/pending", "/subagents", "/take"]):
        start = names.index(sequence[0])
        assert names[start:start + len(sequence)] == sequence
    for name, (owner, _) in catalog.TERMINAL_COMMANDS.items():
        assert name not in HOST_COMMANDS and name[1:] in COMMAND_NAMES
        assert name not in visible_commands(replace(host, disabled_plugins=(owner,)))
        with monkeypatch.context() as m:
            m.delitem(catalog.PACKAGES, owner)
            assert name not in visible_commands(host)


def test_terminal_declarations_cannot_claim_other_routes():
    item = catalog.PACKAGES["builtin.skills"]
    for name in ("/plan", "/help", "/mcp"):
        forged = replace(item.manifest.terminal, name=name)
        package = replace(item, manifest=replace(item.manifest, terminal=forged))
        with pytest.raises(ValueError, match="归属冲突"):
            catalog.catalog({item.descriptor.id: package}, {}, catalog.compatibility, HOST_COMMANDS)


@pytest.mark.parametrize("extra", ['visibility = "hidden"', 'detail_plugin = "builtin.agents"', 'handler = "call"'])
def test_invalid_terminal_metadata(extra):
    key = "builtin.skills"
    raw = (directory(key) / "plugin.toml").read_bytes()
    with pytest.raises(ValueError, match="终端命令"):
        parse_manifest(key, raw + b"\n" + extra.encode())
