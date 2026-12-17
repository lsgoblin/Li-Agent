"""集中保存 Agent 的可变状态，供上下文管理和会话恢复使用。"""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from hashlib import sha256
from typing import Any


PROTECTED_STOPS = frozenset({"requires_approval", "no_progress", "interrupted_tools"})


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
    turn_start_step: int = 0
    context_error: str = ""
    summary_pending_until: int = 0
    summary_attempted_until: int = 0
    summary_stage: str = ""
    summary_missing_usage: int = 0
    prompt_sample: dict[str, Any] | None = None

    def next_turn(self, prompt: str) -> AgentState:
        """仅在正常完成后追加要求；累计历史与用量保持不变。"""
        return self._append_prompt(prompt, steering=False)

    def steer(self, prompt: str) -> AgentState:
        """从安全方向调整边界追加用户要求，沿用本轮预算。"""
        return self._append_prompt(prompt, steering=True)

    def _append_prompt(self, prompt: str, *, steering: bool) -> AgentState:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt 必须是非空字符串。")
        if steering:
            if self.finished or self.stop_reason != "steered":
                raise ValueError("仅安全暂停的 steered 状态可追加方向调整。")
        elif not self.finished or self.stop_reason != "done":
            raise ValueError(f"仅正常完成的会话可提交新一轮：{self.stop_reason}。")
        state = deepcopy(self)
        state.messages.append({"role": "user", "content": prompt})
        state.finished = False
        state.stop_reason = ""
        state.recent_actions = []
        if not steering:
            state.turn_start_step = state.step
        return state

    def record_action(self, signature: str, limit: int) -> bool:
        """记录一次动作签名，返回是否已构成“无进展”。"""
        digest = "sha256:" + sha256(signature.encode("utf-8", errors="surrogatepass")).hexdigest()
        self.recent_actions.append(digest)
        window = self.recent_actions[-limit:]
        # 旧会话保留原始签名，避免改变既有审批记录绑定的状态。
        return len(window) == limit and all(item in (digest, signature) for item in window)
