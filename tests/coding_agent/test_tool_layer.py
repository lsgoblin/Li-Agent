"""Standalone tools must remain usable without loading host or plugin modules."""

import subprocess
import sys


def test_standalone_tools():
    subprocess.run([sys.executable, "-c", """
import asyncio
import importlib
import pkgutil
import sys

import coding_agent.tools as tools
for module in pkgutil.walk_packages(tools.__path__, tools.__name__ + "."):
    importlib.import_module(module.name)

from coding_agent.tools.memory import create_memory_tool
from coding_agent.tools.subagent import create_delegate_tool
from coding_agent.tools.shell.bash import create_bash_tool
from agent_core.tools import ToolResult

notes = []
def storage(*, default=None, value=None):
    if value is not None:
        notes[:] = value
    return notes

async def dispatch(*, task, on_update):
    return ToolResult(True, task)

async def check():
    memory = create_memory_tool(storage, lambda: ("private-token",))
    assert not (await memory.execute("save", "private-token")).ok
    assert (await memory.execute("save", "note")).ok
    assert (await memory.execute("search")).content == '["note"]'
    delegate = create_delegate_tool(dispatch)
    assert not (await delegate.execute(task=" ", on_update=None)).ok
    assert (await delegate.execute(task="inspect", on_update=None)).content == "inspect"
    assert not (await create_bash_tool().execute(command="echo denied", permissions="read-only")).ok

asyncio.run(check())
blocked = ("coding_agent.builtin", "coding_agent.harness", "coding_agent.plugin_runtime")
assert not [name for name in sys.modules if name.startswith(blocked)]
"""], check=True)
