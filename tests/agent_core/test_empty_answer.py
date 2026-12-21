"""工具完成后，最终答复必须有可见正文。"""

import pytest

from agent_ai.types import StreamEvent
from agent_core.loop import run
from agent_core.tools import Tool, ToolRegistry, ToolResult


@pytest.mark.parametrize("mode", ["normal", "recover", "blank", "tool", "limit", "error"])
async def test_final_answer_after_tool(mode):
    tools = ToolRegistry()
    executions, requests, events = [], [], []

    async def read():
        executions.append("read")
        return ToolResult(True, "已有结果")

    tools.register(Tool("read", "read", {"type": "object"}, read))

    async def stream(messages, schemas):
        requests.append((list(messages), bool(schemas)))
        if len(requests) == 1 or mode == "tool" and len(requests) == 3:
            yield StreamEvent("tool_call", tool_name="read", tool_call_id="one", tool_args_raw="{}")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        if mode == "normal" or len(requests) == 3 and mode == "recover":
            yield StreamEvent("text_delta", text="答复")
        elif len(requests) == 3:
            if mode == "error":
                raise TimeoutError()
            yield StreamEvent("reasoning_delta", text="思考")
            yield StreamEvent("text_delta", text=" \n")
        yield StreamEvent("done", finish_reason="stop")

    state = await run("任务", stream=stream, tools=tools, on_event=events.append,
                      max_steps=2 if mode == "limit" else 5, max_retries=2, retry_base_delay=0)
    assert executions == ["read"]
    assert [enabled for _, enabled in requests] == ([True, True] if mode in ("normal", "limit")
                                                   else [True, True, False])
    assert [e.data["answer_only"] for e in events if e.kind == "turn_start"] == [
        not enabled for _, enabled in requests
    ]
    assert state.step == len(requests)
    assert state.messages[2]["content"] == "已有结果"
    assert [e.kind for e in events].count("turn_end") == state.step
    assert events[-1].data["finished"] == state.finished
    if mode in ("normal", "recover"):
        assert state.finished and state.stop_reason == "done"
        assert len(state.messages) == 4 and state.messages[-1]["content"] == "答复"
    else:
        assert not state.finished and len(state.messages) == 3
        assert state.stop_reason == ("model_error:TimeoutError" if mode == "error" else "model_empty_answer")
        assert events[-2].kind == "error"
