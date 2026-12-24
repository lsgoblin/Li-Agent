"""Session task storage and command registration."""

from functools import partial

from ...plugin_runtime.storage import builtin_value
from ...tools.todo import create_todo_tool, progress as task_progress


def _storage(config):
    return partial(builtin_value, config, "builtin.todo", "session", "tasks")


def progress(config, items=None):
    return task_progress(_storage(config), items)


def register(ctx, config):
    ctx.tools.register(create_todo_tool(_storage(config)),
                       summary="Track session progress.",
                       guidance="Skip simple tasks unless requested. Update multi-step progress as it changes. Read without arguments before resuming. "
                       "Replace the complete list via items, preserve unrelated items and mark done only when finished.")


def command(args, config, store, session_id):
    if args or session_id is None:
        raise ValueError("请在已有会话使用 /todo")
    with store.claim(session_id):
        return config, progress(config), None


def register_command(ctx):
    ctx.commands.register("todo", "查看会话任务进度", command)
