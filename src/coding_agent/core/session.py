"""session 持久化与崩溃恢复 —— 必须自己写。

目标不是"存个日志"，是能断点续跑：进程被杀掉后，重新打开仍在原来的步数上继续。

落盘内容至少包含：
    session_id、任务描述、AgentState.messages、step、token 统计、stop_reason

设计要点：
- 每完成一步就落盘，不是最后才写
- 追加写 JSONL 比反复覆写整个 JSON 更安全，也便于排障时按行回放
- 工具调用要有幂等标记：恢复时不能把已经成功的写文件操作再执行一遍
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_core.state import AgentState


class SessionStore:
    def __init__(self, root: str | Path = ".agent-sessions") -> None:
        self.root = Path(root)

    def new_session(self, task: str) -> str:
        raise NotImplementedError("核心：自己实现")

    def append_step(self, session_id: str, record: dict[str, Any]) -> None:
        raise NotImplementedError("核心：自己实现")

    def load(self, session_id: str) -> AgentState:
        raise NotImplementedError("核心：自己实现")

    def list_sessions(self) -> list[str]:
        raise NotImplementedError("核心：自己实现")
