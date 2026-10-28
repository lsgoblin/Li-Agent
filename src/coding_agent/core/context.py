"""编程任务的上下文压缩 —— 必须自己写，也是面试最能聊的一块。

顺序不能反：先截断，再摘要。

1. 截断（20 行逻辑就能上线）：保留 system + 最近 N 轮 + 首轮任务描述。
2. 摘要（后做）：把早期对话交给模型压成一段「已确认的事实」。
3. 检索召回（可选）：早期细节按需取回，而不是全塞。

反过来先做摘要，会把关键报错吃掉 —— 这是最典型的失忆原因。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class CompactPolicy:
    # 上下文占模型窗口的比例，超过就触发压缩
    trigger_ratio: float = 0.7
    # 压缩后保留的最近轮数
    keep_recent_turns: int = 6
    # 是否启用摘要（先关掉，跑通截断再说）
    use_summary: bool = False


def should_compact(messages: list[dict[str, Any]], policy: CompactPolicy) -> bool:
    """判断是否需要压缩。先用粗估：字符数 / 3 当作 token 数。"""
    raise NotImplementedError("核心：自己实现")


async def compact(messages: list[dict[str, Any]], policy: CompactPolicy) -> list[dict[str, Any]]:
    """返回压缩后的 messages，不修改入参。"""
    raise NotImplementedError("核心：自己实现")
