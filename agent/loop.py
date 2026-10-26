"""agent 主循环 —— 本项目的心脏，必须自己写。

一次完整的循环：

    组装 messages -> 调 llm.stream() -> 流式渲染
        -> 若模型请求工具：逐个执行，结果回灌 messages -> 下一轮
        -> 若模型不再请求工具：结束

三个终止条件，缺一不可：

1. 模型自己不再请求工具（正常结束）
2. 达到 max_steps（防跑飞）
3. 无进展检测触发（连续相同调用或相同错误）

设计原因写进 docs/decisions.md，不要只留在脑子里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import Config


@dataclass
class AgentState:
    """agent 的全部可变状态。

    状态集中在一个结构里，是为了让上下文压缩和崩溃恢复有唯一入口。
    不要把这些字段拆成十几个模块级变量。
    """

    messages: list[dict[str, Any]] = field(default_factory=list)
    step: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    # 用于无进展检测：最近若干次 (工具名, 参数摘要) 或错误摘要
    recent_actions: list[str] = field(default_factory=list)
    finished: bool = False
    stop_reason: str = ""

    def record_action(self, signature: str, limit: int) -> bool:
        """记录一次动作签名，返回是否已构成“无进展”。"""
        self.recent_actions.append(signature)
        window = self.recent_actions[-limit:]
        return len(window) == limit and len(set(window)) == 1


async def run(task: str, config: Config) -> AgentState:
    """执行一个任务，返回最终状态。

    实现顺序（先跑通再增强）：
    1. 只有 read + edit + bash 三个工具时的最小闭环
    2. 流式渲染与 token 统计
    3. 危险操作审批
    4. 上下文压缩
    5. 失败恢复与无进展检测
    """
    raise NotImplementedError("核心：自己实现 agent loop")
