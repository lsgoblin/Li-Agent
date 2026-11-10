"""旧 DeepSeek 导入入口；新代码使用 agent_ai.openai_compatible。"""

from collections.abc import AsyncIterator
from typing import Any

from .openai_compatible import parse_usage, stream_chat as _stream_chat
from .types import StreamEvent

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"


def stream_chat(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]], *,
    api_key: str, base_url: str = DEFAULT_BASE_URL, model: str = DEFAULT_MODEL,
    max_tokens: int | None = None,
) -> AsyncIterator[StreamEvent]:
    """保留旧默认参数，返回同一个通用流以维护关闭/取消行为。"""
    return _stream_chat(messages, tools, api_key=api_key, base_url=base_url,
                        model=model, max_tokens=max_tokens)


__all__ = ["stream_chat", "parse_usage", "DEFAULT_BASE_URL", "DEFAULT_MODEL"]
