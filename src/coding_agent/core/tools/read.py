"""read 工具：按路径读文件，带行号，支持区间。"""

from __future__ import annotations

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "相对工作目录的文件路径"},
        "offset": {"type": "integer", "description": "起始行，1 开始", "default": 1},
        "limit": {"type": "integer", "description": "最多读多少行", "default": 400},
    },
    "required": ["path"],
}


async def execute(path: str, offset: int = 1, limit: int = 400) -> ToolResult:
    """返回带行号的文本。

    要注意的三点：
    - 大文件必须截断，并明确告诉模型「还有多少行没显示」，否则它会以为读完了
    - 二进制文件直接拒绝，不要吐乱码
    - 路径越界交给 safety.check_path 判断，这里不做第二套规则
    """
    raise NotImplementedError("核心：自己实现 read")


READ = Tool(
    name="read",
    description="读取文件内容，返回带行号的文本。大文件会被截断，截断时会提示剩余行数。",
    parameters=SCHEMA,
    execute=execute,
)
