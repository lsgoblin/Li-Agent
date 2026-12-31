import json

from agent_core.tools import Tool, ToolResult
from ...core.disk import run_disk
from ...core.project_notes import MAX_TEXT, NoteError, checked_text, decode


def retrieve(storage, query="", secrets=()):
    notes = decode(storage(default=[]), secrets)
    return [note.text for note in notes.matching(query)]


def access(storage, keys, action, text=""):
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise NoteError("记忆文本上限为 500 字。")
    secrets = keys()
    if action == "search":
        return json.dumps(retrieve(storage, text, secrets), ensure_ascii=False)
    if action not in ("save", "forget"):
        raise NoteError("仅支持查询、建议保存或建议遗忘。")
    text = checked_text(text, secrets)
    notes = retrieve(storage, secrets=secrets)
    if action == "forget" and text not in notes:
        return "该记忆已不存在。"
    if action == "save" and text in notes:
        return "该记忆已存在。"
    command = "propose" if action == "save" else "forget"
    return f"仅为建议，未写入。请用户本人输入 /memory {command} 后接所选原文，预览后确认。"


def create_memory_tool(storage, keys):
    async def execute(action, text=""):
        try:
            return ToolResult(True, await run_disk(access, storage, keys, action, text))
        except NoteError as exc:
            return ToolResult(False, str(exc))
        except (OSError, ValueError, RuntimeError):
            return ToolResult(False, "项目记忆不可用，请核对授权和记录。")

    schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["search", "save", "forget"]},
              "text": {"type": "string", "maxLength": MAX_TEXT}}, "required": ["action"], "additionalProperties": False}
    return Tool("memory", "Search notes. Save and forget are suggestions only, pending user confirmation.", schema, execute)
