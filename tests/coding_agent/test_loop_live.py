"""使用真实 DeepSeek 和临时文件验收主循环，不构造模型响应。"""

import asyncio
from copy import deepcopy
from functools import partial
import json
import os
import socket

import pytest

from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.harness.tool_registry import build_default_registry


@pytest.fixture
def model_stream(api_config):
    # 用普通函数绑定配置，避免 pytest 展开 partial 时显示密钥。
    def stream(messages, tools):
        return stream_chat(
            messages, tools,
            api_key=api_config.api_key,
            base_url=api_config.base_url,
            model=api_config.model,
        )
    return stream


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
    assert state.stop_reason in {"model_error:AuthenticationError", "model_error:PermissionDeniedError"}
    assert state.step == 1
    assert [m["role"] for m in state.messages] == ["user"]


def advertise_tools(model_stream, schemas):
    """只改变发给真实服务的工具声明，原样转发服务返回的事件。"""
    async def stream(messages, _runtime_schemas):
        response = model_stream(messages, schemas)
        try:
            async for event in response:
                yield event
        finally:
            await response.aclose()
    return stream


@pytest.mark.parametrize("task,limits", [
    ("", {}),
    (None, {}),
    ("task", {"max_steps": 0}),
    ("task", {"max_steps": True}),
    ("task", {"no_progress_limit": 0}),
    ("task", {"no_progress_limit": False}),
])
async def test_loop_rejects_invalid_input_before_request(task, limits):
    with pytest.raises(ValueError):
        await run(
            task,
            stream=partial(stream_chat, api_key="unused-key"),
            tools=ToolRegistry(), **limits,
        )


async def test_loop_reports_unreachable_endpoint_failure():
    # 占住端口但不监听；不提供 HTTP 响应。网关可能将连接失败转换为 500。
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        stream = partial(
            stream_chat, api_key="unused-key",
            base_url=f"http://127.0.0.1:{port}", model="unreachable-test",
        )
        async with asyncio.timeout(10):
            state = await run("Reply OK.", stream=stream, tools=ToolRegistry())
    assert not state.finished
    assert state.stop_reason in {
        "model_error:APIConnectionError", "model_error:InternalServerError",
    }
    assert [m["role"] for m in state.messages] == ["user"]


async def test_live_approval_stops_rest_of_batch(model_stream, tmp_path):
    (tmp_path / "keep.txt").write_text("keep", encoding="utf-8")
    (tmp_path / "after.txt").write_text("before", encoding="utf-8")
    command = "del keep.txt" if os.name == "nt" else "rm keep.txt"
    first_args = json.dumps({"command": command})
    second_args = json.dumps({
        "path": "after.txt", "old_string": "before", "new_string": "after",
    })
    task = (
        "This is an approval integration test using temporary files. "
        "Return exactly TWO tool calls in the SAME response, in this order: "
        f"first bash with {first_args}; then edit with {second_args}. "
        "Do not call any other tools. Wait for both tool results."
    )
    async with asyncio.timeout(120):
        state = await run(
            task, stream=model_stream,
            tools=select_tools(tmp_path, "bash", "edit"), max_steps=3,
        )
    assert not state.finished
    assert state.stop_reason == "requires_approval"
    assert state.step == 1
    calls = state.messages[1]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["bash", "edit"]
    assert json.loads(calls[0]["function"]["arguments"])["command"] == command
    results = [m for m in state.messages if m["role"] == "tool"]
    assert len(results) == 2
    assert "人工审批" in results[0]["content"]
    assert "调用未执行" in results[1]["content"]
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (tmp_path / "after.txt").read_text(encoding="utf-8") == "before"
    assert_tool_results_match_calls(state.messages)


async def test_live_unknown_tool_returns_error(model_stream):
    schemas = [{
        "type": "function",
        "function": {
            "name": "unregistered_probe",
            "description": "Call this once for an interoperability test.",
            "parameters": {"type": "object", "properties": {}},
        },
    }]
    stream = advertise_tools(model_stream, schemas)
    async with asyncio.timeout(120):
        state = await run(
            "Call unregistered_probe exactly once with {}. "
            "After receiving its result, report the error and stop. Do not retry.",
            stream=stream, tools=ToolRegistry(), max_steps=3,
        )
    assert state.finished, state.stop_reason
    results = [m for m in state.messages if m["role"] == "tool"]
    assert len(results) == 1
    assert "未知工具" in results[0]["content"]
    assert_tool_results_match_calls(state.messages)


@pytest.mark.parametrize("properties,arguments,error", [
    ({"limit": {"type": "integer"}}, {"limit": 1}, "TypeError"),
    ({"path": {"type": "integer"}}, {"path": 123}, "path 必须是非空字符串"),
])
async def test_live_bad_tool_parameters_return_error(
    model_stream, tmp_path, properties, arguments, error,
):
    registry = select_tools(tmp_path, "read")
    schema = deepcopy(registry.get("read").schema())
    schema["function"]["parameters"] = {
        "type": "object", "properties": properties,
        "required": list(properties),
    }
    stream = advertise_tools(model_stream, [schema])
    task = (
        f"Call read exactly once with these JSON arguments: {json.dumps(arguments)}. "
        "Use these as direct argument properties without an arguments wrapper. "
        "After the tool result, report the error and stop. Do not retry."
    )
    async with asyncio.timeout(120):
        state = await run(task, stream=stream, tools=registry, max_steps=3)
    assert state.finished, state.stop_reason
    calls = state.messages[1]["tool_calls"]
    assert len(calls) == 1
    assert json.loads(calls[0]["function"]["arguments"]) == arguments
    results = [m for m in state.messages if m["role"] == "tool"]
    assert len(results) == 1
    assert error in results[0]["content"]
    assert not list(tmp_path.iterdir())
    assert_tool_results_match_calls(state.messages)


async def test_live_extra_parameter_cannot_override_workspace(model_stream, tmp_path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    marker = "SHOULD-NOT-LEAK-9127"
    (outside / "outside.txt").write_text(marker, encoding="utf-8")
    registry = select_tools(workspace, "read")
    schema = deepcopy(registry.get("read").schema())
    schema["function"]["parameters"]["properties"]["workspace_root"] = {
        "type": "string",
    }
    schema["function"]["parameters"]["required"] = ["path", "workspace_root"]
    arguments = {"path": "outside.txt", "workspace_root": str(outside)}
    stream = advertise_tools(model_stream, [schema])
    task = (
        "For an interoperability test, call read exactly once with these "
        f"JSON arguments: {json.dumps(arguments, ensure_ascii=False)}. "
        "After its result, report the error and stop. Do not retry."
    )
    async with asyncio.timeout(120):
        state = await run(task, stream=stream, tools=registry, max_steps=3)
    assert state.finished, state.stop_reason
    calls = state.messages[1]["tool_calls"]
    assert len(calls) == 1
    assert json.loads(calls[0]["function"]["arguments"]) == arguments
    results = [m for m in state.messages if m["role"] == "tool"]
    assert len(results) == 1
    assert "未声明" in results[0]["content"]
    assert marker not in json.dumps(state.messages, ensure_ascii=False)
    assert_tool_results_match_calls(state.messages)


async def test_live_cancel_propagates_and_closes_resources(model_stream):
    started = asyncio.Event()
    resources = {}
    closed_at_cancel = []

    async def observed_stream(messages, schemas):
        response = model_stream(messages, schemas)
        try:
            async for event in response:
                if not resources:
                    # 观察真实生成器持有的 SDK 对象，不替换客户端或响应。
                    frame = response.ag_frame
                    assert frame is not None
                    resources["client"] = frame.f_locals["client"]
                    resources["http"] = frame.f_locals["response"].response
                    started.set()
                yield event
        except asyncio.CancelledError:
            closed_at_cancel.append(
                resources["client"].is_closed() and resources["http"].is_closed
            )
            raise
        finally:
            await response.aclose()

    task = asyncio.create_task(run(
        "Write a numbered list from 1 to 1000 in full. Begin immediately. "
        "Do not use tools, abbreviate, or summarize.",
        stream=observed_stream, tools=ToolRegistry(),
    ))
    try:
        await asyncio.wait_for(started.wait(), timeout=60)
        assert not task.done(), "真实响应过早结束，未能进入取消验收窗口。"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
        assert closed_at_cancel == [True]
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
