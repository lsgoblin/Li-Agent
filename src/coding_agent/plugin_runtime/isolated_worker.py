"""Trusted bootstrap for a disposable, tool-only Python worker. No host imports."""

import asyncio
import contextlib
import inspect
import json
import resource
import sys
from types import ModuleType, SimpleNamespace


def main():
    for kind, maximum in (
        (resource.RLIMIT_AS, 192 << 20), (resource.RLIMIT_CPU, 3), (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NPROC, 0), (resource.RLIMIT_NOFILE, 32),
    ):
        resource.setrlimit(kind, (maximum, maximum))
    request = json.load(sys.stdin)
    # Only the public Tool and ToolResult definitions, never the agent installation.
    sys.modules["agent_core"] = ModuleType("agent_core")
    tools = sys.modules["agent_core.tools"] = ModuleType("agent_core.tools")
    exec(request["api"], vars(tools))
    registry = tools.ToolRegistry()
    namespace = {"__name__": "isolated_plugin", "__file__": "/plugin.py"}
    with contextlib.redirect_stdout(sys.stderr):
        exec(compile(request["source"], "/plugin.py", "exec"), namespace)
        namespace["register"](SimpleNamespace(tools=SimpleNamespace(register=registry.register)))
        tool = registry.get(request["name"])
        result = tool.execute(**request["arguments"])
        if inspect.isawaitable(result):
            result = asyncio.run(result)
    if type(result) is not tools.ToolResult or type(result.ok) is not bool or type(result.content) is not str:
        raise ValueError("invalid response")
    print(json.dumps([result.ok, result.content], ensure_ascii=False))


if __name__ == "__main__":
    main()
