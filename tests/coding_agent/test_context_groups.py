"""验证截断所需的完整消息组，不模拟模型流。"""

from copy import deepcopy

import pytest

from coding_agent.host import view as context


def request(*ids):
    return {
        "role": "assistant", "content": None,
        "reasoning_content": "先检查两个文件，再决定下一步。",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {
                "name": "read", "arguments": '{"path":"a.py"}',
            }}
            for call_id in ids
        ],
    }


def result(call_id):
    return {"role": "tool", "tool_call_id": call_id, "content": "文件内容"}


def test_groups_preserve_order_reasoning_and_original_messages():
    messages = [
        {"role": "system", "content": "限制工作区"},
        {"role": "user", "content": "检查文件"},
        request("a", "b"), result("a"), result("b"),
        {"role": "assistant", "content": "检查完成", "reasoning_content": "已核对"},
        {"role": "user", "content": "继续检查"},
        request("c"), result("c"),
    ]
    original = deepcopy(messages)
    groups = context.group_messages(messages)
    assert groups == [
        messages[0:1], messages[1:2], messages[2:5],
        messages[5:6], messages[6:7], messages[7:9],
    ]
    assert [message for group in groups for message in group] == original
    assert groups[2][0]["reasoning_content"] == original[2]["reasoning_content"]
    assert groups[3][0]["reasoning_content"] == original[5]["reasoning_content"]
    assert messages == original


def test_results_can_arrive_in_different_id_order():
    messages = [request("a", "b"), result("b"), result("a")]
    assert context.group_messages(messages) == [messages]


@pytest.mark.parametrize("calls", [None, []])
def test_assistant_without_calls_is_a_standalone_group(calls):
    message = {"role": "assistant", "content": "回答", "tool_calls": calls}
    assert context.group_messages([message]) == [[message]]


def test_empty_history_has_no_groups():
    assert context.group_messages([]) == []


@pytest.mark.parametrize("messages", [
    [result("a")],
    [request("a")],
    [request("a", "b"), result("a")],
    [request("a"), result("wrong")],
    [request("a", "b"), result("a"), result("a")],
    [request("a"), result("a"), result("a")],
    [request("a"), {"role": "user", "content": "继续"}, result("a")],
    [request("a"), {"role": "system", "content": "规则"}, result("a")],
    [request("a"), {"role": "assistant", "content": "回答"}, result("a")],
    [request("a", "a"), result("a"), result("a")],
    [request("")],
    [request(None)],
    [request(1)],
    [{"role": "assistant", "tool_calls": "invalid"}],
    [{"role": "assistant", "tool_calls": [None]}],
    [request("a"), {"role": "tool", "tool_call_id": []}],
])
def test_rejects_invalid_tool_pairing_without_mutating_history(messages):
    original = deepcopy(messages)
    with pytest.raises(ValueError, match="工具"):
        context.group_messages(messages)
    assert messages == original


def test_rejects_unsupported_message_role():
    with pytest.raises(ValueError, match="角色"):
        context.group_messages([{"role": "unknown", "content": "text"}])
