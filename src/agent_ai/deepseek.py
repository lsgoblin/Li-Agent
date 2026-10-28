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

from collections.abc import AsyncIterator
from typing import Any

from .types import StreamEvent

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


def stream_chat(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
) -> AsyncIterator[StreamEvent]:
    """返回异步事件流；参数由应用注入，不读取环境变量或应用配置。"""
    raise NotImplementedError("核心：自己实现流式封装")
