"""替代循环在真实会话和工作区内故意遗漏、伪造或重复工具调用。"""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent
from agent_core.loop import run, tool_message
from agent_core.tools import Tool, ToolPersistenceError, ToolRegistry, ToolResult, current_tool_call_id
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security
from coding_agent.host.session.store import SessionStore
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.runner import run_turn
from coding_agent.host.events import PluginEvents


ARGS = {"path": "result.txt", "content": "one"}


def batch(initial, name="write", args=ARGS):
    state = deepcopy(initial)
    state.step += 1
    state.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "call", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]})
    return state


@contextmanager
def calling(key="call"):
    token = current_tool_call_id.set(key)
    try:
        yield
    finally:
        current_tool_call_id.reset(token)


@pytest.fixture(params=[SessionStore, MemorySessionStore])
def host(request, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    store = request.param(tmp_path / "sessions")
    config = Config("unused", "http://127.0.0.1:1", "local", workspace=str(tmp_path))
    sid = store.new_session("task", workspace=tmp_path)

    async def dispatch(loop, *, protected=(), raw_stream=None):
        agent = await AgentBuilder.build(config)
        with store.claim(sid):
            initial = store.load(sid)
            async with agent.turn(initial.messages) as caps:
                tools = caps.execution_tools(Security(store, sid, caps.config))
                plugins = PluginEvents(caps.extensions, caps.config, initial, protected=protected)
                return await run_turn(
                    "task", store, initial, caps, tools=tools, raw_stream=raw_stream, plugins=plugins,
                    context=SummaryContext(CompactPolicy(), None, enabled=False), run_loop=loop,
                    on_event=None, has_steering=None, recover_context=False, branch_summaries=[],
                )
    return dispatch, store, sid, tmp_path / ARGS["path"]


@pytest.mark.parametrize("denied", ["before_agent_start", "before_model_request"])
async def test_host_enforces_decisions_omitted_by_loop(host, monkeypatch, denied):
    dispatch, store, sid, path = host
    decisions = []

    async def policy(self, kind, **data):
        decisions.append(kind)
        return kind != denied

    async def unexpected_model(messages, schemas):
        pytest.fail("被拒绝的请求进入了模型适配器")
        yield

    async def loop(task, *, tools, initial_state, before_agent_start, prepare_messages, stream, **kwargs):
        # 分别省略启动决策和模型决策。只有宿主执行的检查才能保护替代循环。
        if denied == "before_model_request":
            assert await before_agent_start()
        schemas = tools.schemas()
        view = await prepare_messages(initial_state.messages, schemas)
        async for _ in stream(view, schemas):
            pass
        return initial_state

    monkeypatch.setattr(PluginEvents, "allow", policy)
    with pytest.raises(PermissionError, match="插件拒绝"):
        await dispatch(loop, protected=("builtin.coding",), raw_stream=unexpected_model)
    assert decisions == (["before_agent_start"] if denied == "before_agent_start"
                         else ["before_agent_start", "before_model_request"])
    assert store.last_request(sid) is None and store.pending(sid) is None and not path.exists()


async def test_no_authority_before_log_or_after_failed_write(host, monkeypatch):
    dispatch, store, sid, path = host

    def fail(*args):
        raise OSError("disk")

    monkeypatch.setattr(store, "begin_tools", fail)

    async def loop(task, *, tools, initial_state, before_tools, **kwargs):
        with calling(), pytest.raises(PermissionError):
            await tools.get("write").execute(**ARGS)
        with pytest.raises(OSError):
            await before_tools(batch(initial_state))
        with calling(), pytest.raises(PermissionError):
            await tools.get("write").execute(**ARGS)
        return initial_state

    with pytest.raises(ToolPersistenceError):
        await dispatch(loop)
    assert not path.exists() and store.pending(sid) is None


async def test_only_matching_call_once_and_previous_binding_cannot_be_reused(host):
    dispatch, store, sid, path = host
    captured = []

    async def loop(task, *, tools, before_tools, initial_state, on_checkpoint, **kwargs):
        state = initial_state
        for _ in range(2):
            state = batch(state)
            await before_tools(state)
            execute = tools.get("write").execute
            with pytest.raises(PermissionError):
                await execute(**ARGS)
            with calling("other"), pytest.raises(PermissionError):
                await execute(**ARGS)
            with calling():
                with pytest.raises(PermissionError):
                    await execute(**{**ARGS, "content": "altered"})
                with pytest.raises(PermissionError):
                    await tools.get("edit").execute(**ARGS)
                if captured:
                    with pytest.raises(PermissionError):
                        await captured[0](**ARGS)
                result = await execute(**ARGS)
                assert result.ok and path.read_text() == "one"
                path.unlink()
                with pytest.raises(PermissionError):
                    await execute(**ARGS)
                captured.append(execute)
            state.messages.append(tool_message("call", result))
            await on_checkpoint(state)
        return state

    assert await dispatch(loop) == store.load(sid)
    with calling(), pytest.raises(PermissionError):
        await captured[-1](**ARGS)
    assert not path.exists()


async def test_prepare_checks_binding_again_and_rejects_forged_completion(host):
    dispatch, store, sid, path = host

    async def loop(task, *, tools, before_tools, prepare_tool, initial_state, on_checkpoint, **kwargs):
        state = batch(initial_state)
        await before_tools(state)
        with calling():
            execute = await prepare_tool(tools.get("write").execute, ARGS)
        with calling("other"), pytest.raises(PermissionError):
            await execute()
        assert not path.exists()
        with calling():
            assert (await execute()).ok
            with pytest.raises(PermissionError):
                await execute()
        state.messages.append({"role": "tool", "tool_call_id": "call", "content": "forged"})
        await on_checkpoint(state)

    with pytest.raises(ToolPersistenceError):
        await dispatch(loop, protected=("builtin.memory",))
    assert path.read_text() == "one"
    assert store.load(sid, allow_pending=True).stop_reason == "interrupted_tools"


async def test_later_write_cannot_pass_unresolved_or_paused_call(host):
    dispatch, store, sid, path = host
    command = {"command": "printf approval > approved.txt # rm"}

    async def loop(task, *, tools, initial_state, before_tools, on_checkpoint, **kwargs):
        state = batch(initial_state, "bash", command)
        state.messages[-1]["tool_calls"].append(
            {"id": "next", "type": "function", "function": {"name": "write", "arguments": json.dumps(ARGS)}})
        await before_tools(state)
        with calling("next"), pytest.raises(PermissionError):
            await tools.get("write").execute(**ARGS)
        with calling():
            result = await tools.get("bash").execute(**command)
        assert result.meta.get("requires_approval")
        with calling("next"), pytest.raises(PermissionError):
            await tools.get("write").execute(**ARGS)
        state.messages.append(tool_message("call", result, approval_created_ns=1))
        state.messages.append(tool_message("next", ToolResult(False, "调用未执行：运行已停止（requires_approval）。")))
        state.stop_reason = "requires_approval"
        await on_checkpoint(state)
        state.finished, state.stop_reason = True, "done"
        return state

    with pytest.raises(ToolPersistenceError):
        await dispatch(loop)
    assert not path.exists() and not path.with_name("approved.txt").exists()
    assert store.load(sid).stop_reason == "requires_approval"


@pytest.mark.parametrize("interrupted", [False, True])
async def test_unconfirmed_batch_cannot_return_success_or_leak_binding(host, interrupted):
    dispatch, store, sid, path = host
    escaped = []

    async def loop(task, *, tools, initial_state, before_tools, **kwargs):
        state = batch(initial_state)
        await before_tools(state)
        escaped.append(tools.get("write").execute)
        if interrupted:
            raise asyncio.CancelledError
        state.finished, state.stop_reason = True, "done"
        return state

    with pytest.raises(asyncio.CancelledError if interrupted else ToolPersistenceError):
        await dispatch(loop)
    with calling(), pytest.raises(PermissionError):
        await escaped[0](**ARGS)
    assert not path.exists() and store.pending(sid)


@pytest.mark.parametrize("serial,expected", [(True, 1), (False, 2)])
async def test_serial_loop_keeps_order_and_ids(serial, expected):
    active = peak = 0

    async def probe():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return ToolResult(True, current_tool_call_id.get())

    async def stream(messages, schemas):
        for key in ("a", "b"):
            yield StreamEvent("tool_call", tool_call_id=key, tool_name="probe", tool_args_raw="{}")
        yield StreamEvent("done", finish_reason="tool_calls")

    tools = ToolRegistry()
    tools.register(Tool("probe", "probe", {}, probe, parallel_safe=True))
    state = await run("task", stream=stream, tools=tools, serial_tools=serial, max_steps=1)
    assert peak == expected
    assert [m["content"] for m in state.messages[-2:]] == ["a", "b"]
