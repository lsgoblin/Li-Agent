"""最新工具结果只在发送时缩短。模型请求故障在本地注入。"""

import asyncio
from copy import deepcopy

import pytest

from agent_ai.types import StreamEvent
from agent_core.loop import run
from agent_core.tools import Tool, ToolRegistry, ToolResult
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.view import group_messages


@pytest.mark.parametrize("failure", ["retry", "cancel"])
async def test_ansi_result_is_sent_once_without_replaying_tool(failure):
    output = "exit_code=0\n" + "\x1b[31mhello\x1b[0m" * 3650 + "\n耗时：0.01s"
    calls, requests, checkpoints = [], [], []
    tools = ToolRegistry()

    async def execute():
        calls.append(1)
        return ToolResult(True, output)

    tools.register(Tool("bash", "synthetic", {"type": "object"}, execute))
    policy = CompactPolicy(64_000)
    context = SummaryContext(policy, None)
    context.system_prompt = "system"

    async def stream(messages, schemas):
        requests.append(deepcopy(messages))
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_call_id="run1", tool_name="bash", tool_args_raw="{}")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        if len(requests) == 2:
            if failure == "cancel":
                raise asyncio.CancelledError
            raise TimeoutError
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    async def save(state):
        checkpoints.append(deepcopy(state))

    async def start(initial=None):
        return await run("task", stream=stream, tools=tools, prepare_messages=context,
                         max_steps=4, max_retries=1, retry_base_delay=0,
                         initial_state=initial, on_checkpoint=save)

    if failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await start()
        assert checkpoints[-1].stop_reason == "cancelled"
        state = await start(checkpoints[-1])
    else:
        state = await start()
    assert state.finished and calls == [1]
    assert state.messages[-2]["content"] == output
    assert requests[1] == requests[2]
    assert policy.estimate(requests[1], tools.schemas()) <= 64_000
    assert policy.estimate(state.messages[:-1], tools.schemas()) > 64_000
    result = group_messages(requests[1])[-1][-1]
    assert result["tool_call_id"] == "run1"
    assert result["content"] == output.replace("\x1b[31m", "").replace("\x1b[0m", "")


@pytest.mark.parametrize("model", ["unknown", "DeepSeek-V4.1-Flash"])
async def test_share_space_preserving_status_log_approval_and_originals(model):
    policy = CompactPolicy(3000, model=model)
    context = SummaryContext(policy, None)
    context.system_prompt = "规则" * 20
    schemas = [{"description": "schema" * 100}]
    trailer = "\n命令执行超时（10 秒）\n耗时：10.01s\n[输出已截断，末行仅保留尾部；完整日志：/tmp/a.log]"
    messages = [
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "old" * 3000},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": key, "function": {"name": name, "arguments": "{}"}}
            for key, name in [("a", "bash"), ("b", "read"), ("c", "bash")]]},
        {"role": "tool", "tool_call_id": "a", "content": "工具执行失败：exit_code=7\n" + "中😀" * 5000 + trailer},
        {"role": "tool", "tool_call_id": "b", "content": "\x1b[31m开头" + '"\\' * 6000 + "末尾"},
        {"role": "tool", "tool_call_id": "c", "content": "工具执行失败：该命令需要人工审批，尚未执行。",
         "approval_required": True, "approval_contract": 3},
    ]
    original = deepcopy(messages)
    view = await context(messages, schemas)
    assert policy.estimate(view, schemas) <= 3000
    call, a, b, c = group_messages(view)[-1]
    assert call == messages[2] and messages == original
    assert a["content"].startswith("工具执行失败：exit_code=7\n中😀") and a["content"].endswith(trailer)
    assert b["content"].startswith("\x1b[31m开头") and b["content"].endswith("末尾")
    assert "已截断" in a["content"] and "已截断" in b["content"]
    assert c == {"role": "tool", "tool_call_id": "c", "content": messages[-1]["content"]}
    assert context.trace["kept"] == [[1, 1], [3, 3]]
    assert context.summary_until == 0


async def test_escaped_output_needs_truncation_even_after_cleaning():
    policy = CompactPolicy(64_000)
    context = SummaryContext(policy, None)
    context.system_prompt = "system" * 1200
    schemas = [{"description": "schema" * 1000}]
    text = "exit_code=0\n" + ('\x1b[0m' + '"' * 12) * 3190 + "末尾\n耗时：1.00s"
    messages = [
        {"role": "user", "content": "task"},
        {"role": "assistant", "tool_calls": [
            {"id": "run2", "function": {"name": "bash", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "run2", "content": text},
    ]
    view = await context(messages, schemas)
    assert 63_990 <= policy.estimate(view, schemas) <= 64_000
    excerpt = view[-1]["content"]
    assert "\x1b" not in excerpt and "已截断" in excerpt and "run2" in excerpt
    assert excerpt.startswith("exit_code=0\n") and excerpt.endswith("末尾\n耗时：1.00s")
    assert messages[-1]["content"] == text
    large = SummaryContext(CompactPolicy(964_000), None)
    assert (await large(messages, schemas))[-1]["content"] == text.replace("\x1b[0m", "")
