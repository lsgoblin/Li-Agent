import json

from agent_core.tools import Tool, ToolResult
from ...core.disk import run_disk
from ...core.export import redact


def retrieve(storage, query=""):
    notes = storage(default=[])
    if not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
        raise ValueError("项目记忆格式无效")
    return [note for note in notes if query.casefold() in note.casefold()]


def access(storage, keys, action, text=""):
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError("记忆文本上限为 500 字")
    if action == "search":
        return json.dumps(retrieve(storage, text), ensure_ascii=False)
    if action not in ("save", "forget") or not text.strip():
        raise ValueError("保存或删除记忆需要非空文本")
    text = text.strip()
    notes = [note for note in retrieve(storage) if note != text]
    if action == "save":
        if redact(text, keys()) != text:
            raise ValueError("不能保存当前模型凭据")
        if len(notes) >= 32:
            raise ValueError("项目记忆已满，请先删除不需要的记录")
        notes.append(text)
    storage(value=notes)
    return "已保存项目记忆" if action == "save" else "已删除匹配记忆"


def create_memory_tool(storage, keys):
    async def execute(action, text=""):
        try:
            return ToolResult(True, await run_disk(access, storage, keys, action, text))
        except (OSError, ValueError) as exc:
            return ToolResult(False, str(exc))

    schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["search", "save", "forget"]},
              "text": {"type": "string", "maxLength": 500}}, "required": ["action"], "additionalProperties": False}
    return Tool("memory", "Search, save or forget a project note.", schema, execute)
