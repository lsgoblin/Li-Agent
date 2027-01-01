"""Bash 工具声明与宿主执行参数绑定。"""

from copy import deepcopy
from dataclasses import replace
from functools import partial

from agent_core.tools import Tool
from coding_agent.host.shell.bash_input import DEFAULT_TIMEOUT, MAX_TIMEOUT
from coding_agent.host.shell.execution import execute

SCHEMA = {
    "type": "object",
    "properties": {
        "command": {"type": "string", "description": "要执行的 Bash 命令", "minLength": 1},
        "timeout": {"type": "number", "description": f"超时秒数，可为小数；省略时为 {DEFAULT_TIMEOUT} 秒",
                    "exclusiveMinimum": 0, "maximum": MAX_TIMEOUT},
    },
    "required": ["command"],
    "additionalProperties": False,
}

BASH = Tool(
    name="bash",
    description="使用 Shell 执行命令，初始目录为工作区；返回合流输出尾部最多 2000 行或 51200 字节，先达到者生效；截断时可查看完整日志。",
    parameters=SCHEMA, execute=execute, supports_updates=True,
)


def create_bash_tool(workspace_root=".", *, options=None, shell_path=None, fallback_encoding=None):
    return replace(BASH, parameters=deepcopy(SCHEMA), execute=partial(execute, workspace_root=workspace_root, options=options,
                                        shell_path=shell_path, fallback_encoding=fallback_encoding))
