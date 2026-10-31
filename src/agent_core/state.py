"""集中保存 Agent 的可变状态，供上下文管理和会话恢复使用。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentState:
    messages: list[dict[str, Any]] = field(default_factory=list)
    step: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    # 用于无进展检测：最近若干次 (工具名, 参数摘要) 或错误摘要
    recent_actions: list[str] = field(default_factory=list)
    finished: bool = False
    stop_reason: str = ""
    summary: str = ""
    summary_until: int = 0
    summary_error: str = ""
    session_id: str = ""

    def record_action(self, signature: str, limit: int) -> bool:
        """记录一次动作签名，返回是否已构成“无进展”。"""
        self.recent_actions.append(signature)
        window = self.recent_actions[-limit:]
        return len(window) == limit and len(set(window)) == 1
