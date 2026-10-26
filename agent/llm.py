"""DeepSeek 流式调用封装 —— 必须自己写。

只用 DeepSeek 一家，所以不做多 provider 抽象。要抄的是「流式事件归一化」这个思路：
把 SDK 吐出来的一堆碎事件，收敛成三种内部事件。

    text_delta   ->  追加到 UI，最后拼进 assistant 消息
    tool_call    ->  按 index 累积，可能分片返回
    usage        ->  统计 token

三个坑，先验证再写业务：

1. tool_calls 的 arguments 是分片字符串，必须按 index 累积拼接，最后才 json 解析；
   中途解析一定失败。
2. reasoning_content 是独立字段，不能混进正文。
3. 流式过程中可能先来多个 tool_call，执行要等整条消息结束，不能边流边执行。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal

from .config import Config


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class StreamEvent:
    kind: Literal["text_delta", "tool_call", "usage", "done"]
    text: str = ""
    tool_name: str = ""
    tool_args_raw: str = ""
    usage: Usage | None = None
    raw: dict[str, Any] = field(default_factory=dict)


async def stream_chat(
    config: Config,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> AsyncIterator[StreamEvent]:
    """调用模型，把 SDK 的流式增量归一化成 StreamEvent。"""
    raise NotImplementedError("核心：自己实现流式封装")
