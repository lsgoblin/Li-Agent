"""bash 工具：执行命令并回收 stdout / stderr / 退出码。

模型最依赖这个工具，也最容易在这里把环境搞坏。

实现要点：
- 必须有超时，超时要能真正杀掉子进程树，不能只靠 asyncio.wait_for
- 输出要截断（保留头部和尾部），中间省略，否则一次 ls -R 就把上下文撑爆
- 退出码要如实回传，模型靠它判断成功与否
- 危险命令先过 safety.check_command
- 工作目录固定在 workspace，不允许 cd 出去
"""

from __future__ import annotations

from agent_core.tools import Tool, ToolResult

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "command": {"type": "string", "description": "要执行的 shell 命令"},
        "timeout_sec": {
            "type": "integer",
            "description": "超时秒数，默认 60",
            "default": 60,
        },
    },
    "required": ["command"],
}


async def execute(command: str, timeout_sec: int = 60) -> ToolResult:
    raise NotImplementedError("核心：自己实现 bash")


BASH = Tool(
    name="bash",
    description="在工作目录下执行 shell 命令，返回退出码、stdout 和 stderr。",
    parameters=SCHEMA,
    execute=execute,
)
