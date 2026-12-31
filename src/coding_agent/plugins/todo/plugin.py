from .commands import command
from .tools import create_todo_tool, progress


def register(ctx):
    if ctx.commands:
        ctx.commands.register("todo", ctx.config["help"]["/todo"], command, render=progress)
    if ctx.tools:
        storage = ctx.config["session"]
        ctx.tools.register(create_todo_tool(storage),
                           summary="Track session progress.",
                           guidance="Skip simple tasks unless requested. Update multi-step progress as it changes. Read without arguments before resuming. "
                           "Replace the complete list via items, preserve unrelated items and mark done only when finished.")
