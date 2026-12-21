"""Local stdio example for Li-Agent. No network access or file operations."""

from mcp.server import MCPServer

server = MCPServer("ticket-demo")


@server.tool()
def lookup(number: int) -> str:
    """Look up a ticket number in the demonstration data."""
    return {12: "Issue #12: the settings page does not remember the selected theme."}.get(
        number, f"No demo ticket #{number}."
    )


if __name__ == "__main__":
    server.run(transport="stdio")
