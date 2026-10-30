"""请求输入预算；消息截断下一步实现。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompactPolicy:
    # 应用自设的估算输入阈值，不代表模型窗口大小。
    input_token_budget: int = 32_000

    def __post_init__(self) -> None:
        if (
            type(self.input_token_budget) is not int
            or self.input_token_budget < 1
        ):
            raise ValueError("input_token_budget 必须是正整数。")


def estimate_prompt_tokens(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
) -> int:
    """估算当前请求输入，包含 reasoning 和工具 Schema。"""
    payload = json.dumps(
        {"messages": messages, "tools": tools or []},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # ponytail: 用 UTF-8 字节数加封装余量粗估；
    # 需要提高预算利用率时，再接入经过验证的 tokenizer。
    return len(payload.encode("utf-8")) + 16 * len(messages) + 64


def should_compact(
    messages: list[dict[str, Any]],
    policy: CompactPolicy,
    *,
    tools: list[dict[str, Any]] | None = None,
) -> bool:
    """估算输入严格超过预算时触发截断。"""
    return (
        estimate_prompt_tokens(messages, tools=tools)
        > policy.input_token_budget
    )

def group_messages(
    messages: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """按 assistant 与全部工具结果分组，验证配对，不修改输入。"""
    groups: list[list[dict[str, Any]]] = []
    pending: set[str] = set()

    for message in messages:
        role = message.get("role")

        if pending:
            call_id = message.get("tool_call_id")
            if (
                role != "tool"
                or not isinstance(call_id, str)
                or call_id not in pending
            ):
                raise ValueError("工具请求与结果不配对。")
            groups[-1].append(message)
            pending.remove(call_id)
            continue

        if role == "tool":
            raise ValueError("存在孤立的工具结果。")
        if role not in ("system", "user", "assistant"):
            raise ValueError("不支持的消息角色。")

        groups.append([message])
        if role != "assistant":
            continue

        calls = message.get("tool_calls")
        if calls is None:
            continue
        if not isinstance(calls, list):
            raise ValueError("工具调用必须是列表。")

        for call in calls:
            call_id = call.get("id") if isinstance(call, dict) else None
            if (
                not isinstance(call_id, str)
                or not call_id
                or call_id in pending
            ):
                raise ValueError("工具调用 id 必须是非空且不重复的字符串。")
            pending.add(call_id)

    if pending:
        raise ValueError("工具调用缺少结果。")

    return groups

def compact(
    messages: list[dict[str, Any]],
    policy: CompactPolicy,
    *,
    tools: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """移除最旧的可删消息组，保留固定内容，不修改输入。"""
    groups = group_messages(messages)

    first_user = next(
        (
            index
            for index, group in enumerate(groups)
            if group[0]["role"] == "user"
        ),
        None,
    )
    if first_user is None:
        raise ValueError("上下文缺少初始 user 任务。")

    protected = {
        index
        for index, group in enumerate(groups)
        if group[0]["role"] == "system"
    }
    protected.add(first_user)
    protected.add(max(
        index
        for index, group in enumerate(groups)
        if group[0]["role"] != "system"
    ))

    remaining = list(messages)

    # ponytail: 逐组重估，最坏 O(n²)；长会话再改为可加的组预算。
    for index in range(len(groups)):
        if not should_compact(remaining, policy, tools=tools):
            return remaining
        if index in protected:
            continue

        groups[index] = []
        remaining = [
            message
            for group in groups
            for message in group
        ]

    if should_compact(remaining, policy, tools=tools):
        raise OverflowError("固定消息与最新消息组超过输入预算。")

    return remaining