"""模型层的数据结构冒烟测试。"""

from agent_ai.types import Usage


def test_usage_defaults_to_zero() -> None:
    usage = Usage()
    assert usage.prompt_tokens == 0
    assert usage.completion_tokens == 0
