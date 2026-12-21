"""会话任务清单。省略 items 查询，传入完整列表原子替换。"""

from agent_core.tools import Tool, ToolResult
from ...core.disk import run_disk
from ...plugin_runtime.storage import builtin_value

STATES = ("pending", "in_progress", "done")
SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "items": {"type": "array", "maxItems": 100, "items": {
        "type": "object", "additionalProperties": False, "required": ["task", "status"],
        "properties": {"task": {"type": "string", "maxLength": 500},
                       "status": {"type": "string", "enum": list(STATES)}}}}}}


def progress(config, items=None):
    if items is None:
        items = builtin_value(config, "builtin.todo", "session", "tasks", default=[])
    else:
        if not isinstance(items, list) or len(items) > 100 or not all(
            isinstance(row, dict) and set(row) == {"task", "status"} and row["status"] in STATES
            and isinstance(row["task"], str) and row["task"].strip() and len(row["task"]) <= 500
            for row in items
        ):
            raise ValueError("任务清单最多 100 项，任务需非空且不超过 500 字，状态为 pending/in_progress/done")
        builtin_value(config, "builtin.todo", "session", "tasks", value=items)
    return "\n".join(f"[{row['status']}] {row['task']}" for row in items) or "暂无任务"


def register(ctx, config):
    async def execute(items=None):
        try:
            return ToolResult(True, await run_disk(progress, config, items))
        except (OSError, ValueError) as exc:
            return ToolResult(False, str(exc))

    ctx.tools.register(Tool("todo", "List or replace the tasks for this session.", SCHEMA, execute),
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
