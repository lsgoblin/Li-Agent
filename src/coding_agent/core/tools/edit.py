"""edit 工具：用 old_string / new_string 精确替换 —— 整个项目最容易翻车的地方。

为什么不用行号：模型给的行号几乎总是偏的，改一次代码行号全变。
为什么要求唯一匹配：不唯一的替换等于盲改，宁可报错让它补上下文。

匹配失败的返回信息必须能让模型自救：
    未找到该文本。文件里最接近的一段在第 42 行：
    <相关片段>
"""

from __future__ import annotations

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "相对工作目录的文件路径"},
        "old_string": {
            "type": "string",
            "description": "要被替换的原文，必须与文件内容逐字一致且在同文件中唯一出现",
        },
        "new_string": {"type": "string", "description": "替换后的内容"},
    },
    "required": ["path", "old_string", "new_string"],
}


async def execute(path: str, old_string: str, new_string: str) -> ToolResult:
    """精确替换。

    实现要点：
    - 先统计 old_string 出现次数：0 次 -> 报未找到并给最相似片段；>1 次 -> 要求补上下文
    - 保留文件原有的换行符风格（CRLF / LF 不要混）
    - 写入前做备份或在 meta 里记录原内容摘要，便于回滚核对
    """
    raise NotImplementedError("核心：自己实现 edit")


EDIT = Tool(
    name="edit",
    description="在文件中把唯一的 old_string 替换成 new_string。old_string 必须与原文逐字一致。",
    parameters=SCHEMA,
    execute=execute,
)
