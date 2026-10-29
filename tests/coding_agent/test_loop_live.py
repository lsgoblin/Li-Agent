"""使用真实 DeepSeek 和临时文件验收主循环，不构造模型响应。"""

import asyncio
from functools import partial

import pytest

from agent_ai.deepseek import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.core.tools import build_default_registry


@pytest.fixture
def model_stream(api_config):
    return partial(
        stream_chat,
        api_key=api_config.api_key,
        base_url=api_config.base_url,
        model=api_config.model,
    )


def select_tools(workspace, *names):
    available = build_default_registry(str(workspace))
    selected = ToolRegistry()
    for name in names:
        selected.register(available.get(name))
    return selected


def assert_tool_results_match_calls(messages):
    requested = [
        call["id"]
        for message in messages if message["role"] == "assistant"
        for call in message.get("tool_calls", [])
    ]
    returned = [
        message["tool_call_id"]
        for message in messages if message["role"] == "tool"
    ]
    assert requested
    assert returned == requested


async def test_live_loop_reads_edits_and_verifies(model_stream, tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("version=1\n", encoding="utf-8")
    task = (
        "Use read to inspect target.txt, then use edit to replace exactly "
        "version=1 with version=2. Read the file again to verify the edit. "
        "Finish only after verification. Do not call any other tools."
    )
    async with asyncio.timeout(120):
        state = await run(
            task, stream=model_stream,
            tools=select_tools(tmp_path, "read", "edit"), max_steps=6,
        )

    assert state.finished, state.stop_reason
    assert state.stop_reason == "done"
    assert 2 <= state.step <= 6
    assert state.tokens_in > 0 and state.tokens_out > 0
    assert target.read_text(encoding="utf-8") == "version=2\n"
    assert state.messages[0] == {"role": "user", "content": task}
    assert state.messages[-1]["role"] == "assistant"
    assert state.messages[-1]["content"]
    names = {
        call["function"]["name"]
        for message in state.messages if message["role"] == "assistant"
        for call in message.get("tool_calls", [])
    }
    assert names == {"read", "edit"}
    assert_tool_results_match_calls(state.messages)
    print(f"live loop edit verified, steps={state.step}, stop_reason=done")


async def test_live_loop_stops_at_max_steps(model_stream, tmp_path):
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    async with asyncio.timeout(120):
        state = await run(
            "Make exactly one read call for note.txt before answering. "
            "Wait for the tool result before giving your final answer.",
            stream=model_stream, tools=select_tools(tmp_path, "read"),
            max_steps=1,
        )
    assert not state.finished
    assert state.stop_reason == "max_steps"
    assert state.step == 1
    assert_tool_results_match_calls(state.messages)


async def test_live_loop_stops_repeated_reads(model_stream, tmp_path):
    (tmp_path / "note.txt").write_text("unchanged", encoding="utf-8")
    async with asyncio.timeout(120):
        state = await run(
            'For at least 10 turns, call read with exactly these arguments: '
            '{"path":"note.txt","offset":1,"limit":1}. '
            "Make exactly ONE call per response and wait for its result. "
            "Never change the arguments. Do not give a final answer before "
            "10 calls have completed, even if the contents are unchanged.",
            stream=model_stream, tools=select_tools(tmp_path, "read"),
            max_steps=6, no_progress_limit=2,
        )
    assert not state.finished
    assert state.stop_reason == "no_progress"
    assert state.step == 2
    assert len(state.recent_actions) == 2
    assert_tool_results_match_calls(state.messages)


async def test_live_loop_returns_tool_failure_to_model(model_stream, tmp_path):
    async with asyncio.timeout(120):
        state = await run(
            "Call read for missing.txt. After the tool returns its result, "
            "report the failure and stop. Do not retry or create a file.",
            stream=model_stream, tools=select_tools(tmp_path, "read"),
            max_steps=3,
        )
    assert state.finished, state.stop_reason
    failures = [m for m in state.messages if m["role"] == "tool"]
    assert failures
    assert "工具执行失败：" in failures[0]["content"]
    assert state.messages[-1]["role"] == "assistant"
    assert not (tmp_path / "missing.txt").exists()
    assert_tool_results_match_calls(state.messages)


async def test_live_loop_reports_model_authentication_failure(api_config):
    stream = partial(
        stream_chat,
        api_key="invalid-key-for-integration-test",
        base_url=api_config.base_url,
        model=api_config.model,
    )
    async with asyncio.timeout(120):
        state = await run("Reply with OK.", stream=stream, tools=ToolRegistry())
    assert not state.finished
    assert state.stop_reason == "model_error:AuthenticationError"
    assert state.step == 1
    assert [m["role"] for m in state.messages] == ["user"]
