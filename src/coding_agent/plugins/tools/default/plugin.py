from agent_core.tools import ToolRegistry


def register(ctx):
    ctx.services.register("tools", lambda _: ToolRegistry)
