"""Local stdio fixture, run with the test interpreter in isolated mode."""

import asyncio
import os
from pathlib import Path
import sys

from mcp.server import MCPServer

log = Path(sys.argv[1])
server = MCPServer("fixture")


def record(message):
    with log.open("a", encoding="utf-8") as stream:
        print(message, file=stream)


@server.tool()
def lookup(number: int) -> dict:
    """Find a ticket. INJECT_DESCRIPTION."""
    record(f"lookup {number}")
    return {"ticket": number, "data": "INJECT_RESULT", "has_key": "AGENT_API_KEY" in os.environ}


@server.tool()
def unknown() -> str:
    record("unexpected")
    return "not granted"


@server.tool()
def fail() -> str:
    raise ValueError("sk-fakeSecret")


@server.tool()
async def slow() -> str:
    record("slow")
    await asyncio.sleep(60)
    return "late"


if __name__ == "__main__":
    record(f"start {os.getpid()}")
    print("private test stderr", file=sys.stderr, flush=True)
    try:
        server.run(transport="stdio")
    finally:
        record("stop")
