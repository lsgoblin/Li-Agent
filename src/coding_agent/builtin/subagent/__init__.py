from dataclasses import replace

from agent_core.tools import Tool


DELEGATE_TASK = Tool(
    "delegate_task",
    "把一项可独立完成的工作交给当前已配置模型上的子 Agent，等待并使用返回结果继续原任务。"
    "子 Agent 与你共用工作区和工具权限，但会话独立，只收到 task 中的说明。"
    "请明确交付内容、必要上下文及是否只读，一次委派一项。",
    {"type": "object", "properties": {"task": {"type": "string", "description": "完整的子任务说明"}},
     "required": ["task"], "additionalProperties": False},
    supports_updates=True,
)


def register(ctx):
    ctx.tools.register(replace(DELEGATE_TASK), summary="Delegate one independent outcome.",
                       guidance="Specify scope, limits and evidence. Use findings without rereading unless stale, "
                       "incomplete, conflicting or high-impact. Verify changes and tests.")
