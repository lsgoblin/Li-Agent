"""Standalone tools must remain usable without loading host or plugin modules."""

import subprocess
import sys


def test_standalone_tools():
    subprocess.run([sys.executable, "-c", """
import asyncio
import importlib
import sys

# Import the actual standalone implementations. An empty namespace in a developer
# checkout must not make this check pass by walking zero files.
for module in (
    "filesystem.edit", "filesystem.read", "filesystem.read_image", "filesystem.write",
    "search.discovery", "todo.tools", "web_fetch.fetch", "web_fetch.pdf_worker",
    "web_search.search", "browser.browser", "mcp.tools",
):
    importlib.import_module("coding_agent.plugins." + module)

from coding_agent.plugins.memory.tools import create_memory_tool
from coding_agent.plugins.subagent.tools import create_delegate_tool
from coding_agent.plugins.shell.bash import create_bash_tool
from agent_core.tools import ToolResult

notes = ["confirmed"]
def storage(*, default=None):
    return notes

async def dispatch(*, task, on_update):
    return ToolResult(True, task)

async def check():
    memory = create_memory_tool(storage, lambda: ("private-token",))
    assert not (await memory.execute("save", "private-token")).ok
    proposal = await memory.execute("save", "note")
    assert proposal.ok and "/memory propose" in proposal.content
    assert (await memory.execute("forget", "confirmed")).ok
    assert (await memory.execute("search")).content == '["confirmed"]'
    delegate = create_delegate_tool(dispatch)
    assert not (await delegate.execute(task=" ", on_update=None)).ok
    assert (await delegate.execute(task="inspect", on_update=None)).content == "inspect"
    assert not (await create_bash_tool().execute(command="echo denied", permissions="read-only")).ok

asyncio.run(check())
blocked = ("coding_agent.host.catalog", "coding_agent.host.lifecycle", "coding_agent.host.config", "coding_agent.plugin_runtime")
assert not [name for name in sys.modules if name.startswith(blocked)]
"""], check=True)
