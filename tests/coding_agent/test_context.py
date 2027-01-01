"""上下文预算的纯函数测试；静态消息不用于模拟模型流。"""

from copy import deepcopy

import pytest

from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.host import view as context


@pytest.mark.parametrize("budget", [0, -1, True, False, 1.5, "32000", None])
def test_policy_rejects_invalid_input_budget(budget):
    with pytest.raises(ValueError, match="input_token_budget"):
        CompactPolicy(input_token_budget=budget)


def test_compaction_starts_only_above_input_budget():
    messages = [{"role": "user", "content": "检查文件"}]
    size = context.estimate_prompt_tokens(messages)
    assert not context.should_compact(
        messages, CompactPolicy(input_token_budget=size)
    )
    assert context.should_compact(
        messages, CompactPolicy(input_token_budget=size - 1)
    )


def test_default_budget_accepts_a_short_task():
    assert not context.should_compact(
        [{"role": "user", "content": "检查文件"}], CompactPolicy()
    )


def test_estimate_counts_reasoning_arguments_and_tool_results():
    messages = [
        {"role": "system", "content": "只操作工作区"},
        {"role": "user", "content": "检查文件"},
        {
            "role": "assistant", "content": None,
            "reasoning_content": "先读取文件",
            "tool_calls": [{
                "id": "read_1", "type": "function",
                "function": {"name": "read", "arguments": '{"path":"a.py"}'},
            }],
        },
        {"role": "tool", "tool_call_id": "read_1", "content": "文件内容"},
    ]
    size = context.estimate_prompt_tokens(messages)
    for field in ("content", "reasoning_content"):
        larger = deepcopy(messages)
        larger[2][field] = "x" * 1000
        assert context.estimate_prompt_tokens(larger) > size
    larger = deepcopy(messages)
    larger[2]["tool_calls"][0]["function"]["arguments"] += "x" * 1000
    assert context.estimate_prompt_tokens(larger) > size
    larger = deepcopy(messages)
    larger[3]["content"] += "x" * 1000
    assert context.estimate_prompt_tokens(larger) > size


def test_tool_schemas_can_trigger_compaction():
    messages = [{"role": "user", "content": "检查文件"}]
    tools = [{
        "type": "function",
        "function": {
            "name": "read", "description": "读取文件" * 100,
            "parameters": {"type": "object", "properties": {}},
        },
    }]
    policy = CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(messages)
    )
    assert not context.should_compact(messages, policy)
    assert context.should_compact(messages, policy, tools=tools)


def test_estimate_uses_utf8_size_and_keeps_inputs_unchanged():
    ascii_messages = [{"role": "user", "content": "a" * 100}]
    messages = [{"role": "user", "content": "中" * 100}]
    tools = [{"type": "function", "function": {"name": "read"}}]
    original = deepcopy((messages, tools))
    assert context.estimate_prompt_tokens(messages) > context.estimate_prompt_tokens(
        ascii_messages
    )
    assert context.estimate_prompt_tokens(messages, tools=tools) > 0
    context.should_compact(messages, CompactPolicy(), tools=tools)
    assert (messages, tools) == original


def test_omitted_and_empty_tools_have_the_same_estimate():
    messages = [{"role": "user", "content": "hello"}]
    assert context.estimate_prompt_tokens(messages) == context.estimate_prompt_tokens(
        messages, tools=[]
    )
