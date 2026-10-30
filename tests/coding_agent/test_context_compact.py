"""按完整消息组截断的纯函数测试，不模拟模型流。"""

from copy import deepcopy

import pytest

from coding_agent.core import context


def tool_group(label, size=40):
    return [
        {
            "role": "assistant", "content": None,
            "reasoning_content": f"reasoning:{label}",
            "tool_calls": [
                {"id": f"{label}_{index}", "type": "function", "function": {
                    "name": "read", "arguments": '{"path":"a.py"}',
                }}
                for index in range(2)
            ],
        },
        *[
            {"role": "tool", "tool_call_id": f"{label}_{index}", "content": "x" * size}
            for index in range(2)
        ],
    ]


def prefix():
    return [
        {"role": "system", "content": "只操作工作区"},
        {"role": "user", "content": "检查并修复文件"},
    ]


def test_under_budget_returns_new_list_without_changing_history():
    messages = [*prefix(), *tool_group("old"), *tool_group("new")]
    original = deepcopy(messages)
    result = context.compact(messages, context.CompactPolicy())
    assert result == original
    assert result is not messages
    assert messages == original


def test_exact_budget_keeps_all_messages():
    messages = [*prefix(), *tool_group("old"), *tool_group("new")]
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(messages)
    )
    assert context.compact(messages, policy) == messages


@pytest.mark.parametrize("keep", [1, 2])
def test_drops_oldest_whole_groups_until_budget_fits(keep):
    fixed = prefix()
    groups = [tool_group("old"), tool_group("middle"), tool_group("latest")]
    messages = [*fixed, *(m for group in groups for m in group)]
    original = deepcopy(messages)
    expected = [*fixed, *(m for group in groups[-keep:] for m in group)]
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(expected)
    )
    result = context.compact(messages, policy)
    assert result == expected
    assert not context.should_compact(result, policy)
    assert context.group_messages(result)[-1] == groups[-1]
    assert messages == original


def test_does_not_backfill_old_groups_around_a_large_middle_group():
    fixed = prefix()
    old, middle, latest = tool_group("old"), tool_group("middle", 2000), tool_group("new")
    messages = [*fixed, *old, *middle, *latest]
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens([*fixed, *old, *latest])
    )
    assert context.compact(messages, policy) == [*fixed, *latest]


def test_preserves_all_system_messages_and_latest_non_system_group_in_order():
    fixed = prefix()
    middle_system = {"role": "system", "content": "补充工作区规则"}
    last_system = {"role": "system", "content": "补充输出规则"}
    latest = tool_group("new")
    messages = [*fixed, *tool_group("old"), middle_system, *latest, last_system]
    expected = [*fixed, middle_system, *latest, last_system]
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(expected)
    )
    assert context.compact(messages, policy) == expected


@pytest.mark.parametrize("large_part", ["task", "system", "latest"])
def test_raises_overflow_instead_of_trimming_protected_content(large_part):
    messages = [*prefix(), *tool_group("new")]
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(messages) + 50
    )
    index = {"system": 0, "task": 1, "latest": -1}[large_part]
    messages[index]["content"] = "x" * 5000
    original = deepcopy(messages)
    with pytest.raises(OverflowError):
        context.compact(messages, policy)
    assert messages == original


def test_schema_size_participates_in_truncation():
    fixed = prefix()
    latest = tool_group("new")
    messages = [*fixed, *tool_group("old", 1000), *latest]
    tools = [{"type": "function", "function": {
        "name": "read", "description": "x" * 5000,
        "parameters": {"type": "object", "properties": {}},
    }}]
    original = deepcopy((messages, tools))
    policy = context.CompactPolicy(input_token_budget=context.estimate_prompt_tokens(
        [*fixed, *latest], tools=tools,
    ))
    assert not context.should_compact(messages, policy)
    assert context.should_compact(messages, policy, tools=tools)
    assert context.compact(messages, policy, tools=tools) == [*fixed, *latest]
    assert (messages, tools) == original


def test_schema_size_can_make_fixed_messages_overflow():
    messages = prefix()
    policy = context.CompactPolicy(
        input_token_budget=context.estimate_prompt_tokens(messages)
    )
    tools = [{"type": "function", "function": {
        "name": "read", "description": "x" * 1000,
    }}]
    with pytest.raises(OverflowError):
        context.compact(messages, policy, tools=tools)


@pytest.mark.parametrize("broken", [
    [{"role": "tool", "tool_call_id": "orphan", "content": "x"}],
    tool_group("missing")[:-1],
])
def test_validates_pairing_even_when_history_is_under_budget(broken):
    messages = [*prefix(), *broken, {"role": "assistant", "content": "最新回答"}]
    original = deepcopy(messages)
    with pytest.raises(ValueError, match="工具"):
        context.compact(messages, context.CompactPolicy())
    assert messages == original


@pytest.mark.parametrize("messages", [
    [],
    [{"role": "system", "content": "规则"}],
    [{"role": "assistant", "content": "回答"}],
])
def test_rejects_history_without_initial_user_task(messages):
    with pytest.raises(ValueError, match="user"):
        context.compact(messages, context.CompactPolicy())
