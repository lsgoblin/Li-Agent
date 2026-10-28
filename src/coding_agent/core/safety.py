"""编程工具的危险操作审批 —— 必须自己写。

模型会想当然地执行 rm -rf、git push --force、覆盖配置。
拦住它靠三件事，不是靠提示词：

1. 路径白名单：所有文件工具只能操作 workspace 之下的路径，符号链接要解析后再判断
2. 命令黑名单：明显破坏性的命令直接拒绝执行，返回明确错误让模型换个做法
3. 人工确认：破坏性但合理的操作（删除、强推、装依赖）停下来问一次
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Decision(Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


# 直接拒绝，不给商量
DENY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-rf\s+/(?:\s|$)"),
    re.compile(r"\bgit\s+push\s+.*--force\b"),
    re.compile(r"\bmkfs\b"),
    re.compile(r"\bdd\s+if=.*of=/dev/"),
    re.compile(r":\(\)\s*\{.*\}\s*;\s*:"),
)

# 停下来问一次的
ASK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\b"),
    re.compile(r"\bgit\s+(?:reset|checkout)\s+--hard\b"),
    re.compile(r"\b(?:pip|uv|npm|pnpm)\s+(?:install|add)\b"),
)


@dataclass
class SafetyPolicy:
    workspace_root: str

    def check_path(self, target: str) -> Decision:
        """目标路径是否在 workspace 之内。"""
        raise NotImplementedError("核心：自己实现（注意解析符号链接）")

    def check_command(self, command: str) -> Decision:
        """先匹配 DENY，再匹配 ASK，其余放行。"""
        raise NotImplementedError("核心：自己实现")
