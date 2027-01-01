"""真实模型验证截断后的工具调用；不合成或修改模型事件。"""

import asyncio
from copy import deepcopy

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import compact
from coding_agent.host.view import estimate_prompt_tokens, group_messages
from coding_agent.host.tool_registry import build_default_registry


def read_registry(workspace):
    registry = ToolRegistry()
    registry.register(build_default_registry(str(workspace)).get("read"))
    return registry


@pytest.mark.parametrize("async_prepare", [False, True])
async def test_live_truncated_requests_continue_without_losing_full_history(
    api_config, tmp_path, async_prepare,
):
    (tmp_path / "note.txt").write_text("unchanged", encoding="utf-8")
    registry = read_registry(tmp_path)
    views = []
    requests = []
    task = (
        'For at least 10 turns, call read with exactly these arguments: '
        '{"path":"note.txt","offset":1,"limit":1}. '
        "Make exactly ONE call per response and wait for its result. "
        "Never change the arguments. Do not give a final answer before "
        "10 calls have completed, even if the contents are unchanged."
    )

    def prepare(messages, schemas):
        assert schemas == registry.schemas()
        groups = group_messages(messages)
        # 使用实际历史设定阈值，确保第 3 次请求真实触发删组。
        minimum = messages if len(groups) < 3 else [messages[0], *groups[-1]]
        policy = CompactPolicy(input_token_budget=estimate_prompt_tokens(minimum, tools=schemas))
        original = deepcopy(messages)
        sent = compact(messages, policy, tools=schemas)
        assert messages == original
        assert estimate_prompt_tokens(sent, tools=schemas) <= policy.input_token_budget
        views.append((original, deepcopy(sent)))
        return sent

    async def prepare_async(messages, schemas):
        await asyncio.sleep(0)
        return prepare(messages, schemas)

    def stream(messages, schemas):
        requests.append(deepcopy(messages))
        return stream_chat(
            messages, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model,
        )

    async with asyncio.timeout(120):
        state = await run(
            task, stream=stream, tools=registry,
            max_steps=3, no_progress_limit=10,
            prepare_messages=prepare_async if async_prepare else prepare,
        )

    assert state.stop_reason == "max_steps"
    assert not state.finished
    assert state.step == len(views) == 3
    assert requests == [sent for _, sent in views]
    assert state.tokens_in > 0 and state.tokens_out > 0
    original, sent = views[-1]
    assert len(sent) < len(original)
    assert sent == [original[0], *group_messages(original)[-1]]
    assert state.messages[:len(original)] == original
    groups = group_messages(state.messages)
    assert len(groups) == 4
    assert [message["role"] for message in groups[-1]] == ["assistant", "tool"]
    assert groups[-1][0]["tool_calls"][0]["function"]["name"] == "read"
    assert "reasoning_content" in sent[1]
    assert sent[1] == group_messages(original)[-1][0]
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "unchanged"


async def test_live_large_latest_tool_result_stops_before_next_request(api_config, tmp_path):
    (tmp_path / "large.txt").write_text("x" * 4000, encoding="utf-8")
    registry = read_registry(tmp_path)
    task = (
        "Call read exactly once for large.txt before answering. "
        "Wait for its tool result before giving your final answer."
    )
    policy = CompactPolicy(input_token_budget=estimate_prompt_tokens(
        [{"role": "user", "content": task}], tools=registry.schemas(),
    ))
    sent_count = 0

    def prepare(messages, schemas):
        return compact(messages, policy, tools=schemas)

    def stream(messages, schemas):
        nonlocal sent_count
        sent_count += 1
        return stream_chat(
            messages, schemas, api_key=api_config.api_key,
            base_url=api_config.base_url, model=api_config.model,
        )

    async with asyncio.timeout(120):
        state = await run(
            task, stream=stream, tools=registry, max_steps=3,
            prepare_messages=prepare,
        )

    assert state.stop_reason == "context_overflow"
    assert not state.finished
    assert state.step == sent_count == 1
    assert state.tokens_in > 0 and state.tokens_out > 0
    assert [message["role"] for message in state.messages] == ["user", "assistant", "tool"]
    assert len(group_messages(state.messages)) == 2
    assert "x" * 100 in state.messages[-1]["content"]
