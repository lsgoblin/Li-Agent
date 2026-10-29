"""DeepSeek 流式调用封装，尚未实现。

text_delta 与 reasoning_delta 分别传递正文和 reasoning_content。
工具分片按工具调用 index 累积，保留 id、函数名与完整 arguments 原文。
成功读完响应流且 finish_reason 为 tool_calls 后，按 index 输出完整 tool_call。
运行时收齐事件并确认 done 后，再解析参数和执行工具。

usage 为单次请求的总用量；兼容用量与结束原因同片或独立空 choices 分片。
done 是单次模型响应的最后一个事件，携带 finish_reason，不代表任务成功。
请求异常、取消或缺少结束原因时不输出 done；清理资源后向上传播异常。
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
