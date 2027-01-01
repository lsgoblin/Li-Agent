from copy import deepcopy

from agent_core.tools import Tool, ToolResult
from coding_agent.host.disk import run_disk

STATES = ("pending", "in_progress", "done")
SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "items": {"type": "array", "maxItems": 100, "items": {
        "type": "object", "additionalProperties": False, "required": ["task", "status"],
        "properties": {"task": {"type": "string", "maxLength": 500},
                       "status": {"type": "string", "enum": list(STATES)}}}}}}


def progress(storage, items=None):
    if items is None:
        items = storage(default=[])
    else:
        if not isinstance(items, list) or len(items) > 100 or not all(
            isinstance(row, dict) and set(row) == {"task", "status"} and row["status"] in STATES
            and isinstance(row["task"], str) and row["task"].strip() and len(row["task"]) <= 500
            for row in items
        ):
            raise ValueError("任务清单最多 100 项，任务需非空且不超过 500 字，状态为 pending/in_progress/done")
        storage(value=items)
    return "\n".join(f"[{row['status']}] {row['task']}" for row in items) or "暂无任务"


def create_todo_tool(storage):
    async def execute(items=None):
        try:
            return ToolResult(True, await run_disk(progress, storage, items))
        except (OSError, ValueError) as exc:
            return ToolResult(False, str(exc))

    return Tool("todo", "List or replace the tasks for this session.", deepcopy(SCHEMA), execute)
