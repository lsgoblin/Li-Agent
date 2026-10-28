"""agent 主循环 —— 本项目的心脏，必须自己写。

一次完整的循环：

    组装 messages -> 调注入的 stream() -> 产生运行事件
        -> 若模型请求工具：逐个执行，结果回灌 messages -> 下一轮
        -> 若模型不再请求工具：结束

三个终止条件，缺一不可：

1. 模型自己不再请求工具（正常结束）
2. 达到 max_steps（防跑飞）
3. 无进展检测触发（连续相同调用或相同错误）

设计原因写进 docs/decisions.md，不要只留在脑子里。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from agent_ai.types import StreamEvent

from .state import AgentState
from .tools import ToolRegistry

StreamFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]]], AsyncIterator[StreamEvent]
]


async def run(
    task: str,
    *,
    stream: StreamFn,
    tools: ToolRegistry,
    max_steps: int = 40,
    no_progress_limit: int = 3,
) -> AgentState:
    """执行一个任务，返回最终状态。

    实现顺序（先跑通再增强）：
    1. 只有 read + edit + bash 三个工具时的最小闭环
    2. 运行事件与 token 统计，CLI 消费事件负责渲染
    3. 无进展检测
    4. 由应用层接入安全策略、上下文压缩和会话恢复

    模型调用和工具由应用层注入，不读取环境变量、不导入编程工具或 CLI。
    """
    raise NotImplementedError("核心：自己实现 agent loop")
