"""以宿主提供的会话任务读写操作注册工具。"""

from ...tools.todo import create_todo_tool
from ..registry import CommandAction


def register(ctx, storage):
    ctx.tools.register(create_todo_tool(storage),
                       summary="Track session progress.",
                       guidance="Skip simple tasks unless requested. Update multi-step progress as it changes. Read without arguments before resuming. "
                       "Replace the complete list via items, preserve unrelated items and mark done only when finished.")


def command(args, has_session):
    if args or not has_session:
        raise ValueError("请在已有会话使用 /todo")
    return CommandAction.TODO, "", None
