"""1M 配置下的本地输入边界，不向端点发送长文本。"""

import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.host.main import _session_scope
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.view import estimate_prompt_tokens
from coding_agent.host.session.store import SessionStore


@pytest.fixture
def million(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for key, value in {
        "AGENT_CONTEXT_TOKEN_BUDGET": "1000000", "AGENT_CONTEXT_SAFETY_MARGIN": "4000",
        "AGENT_MAX_OUTPUT_TOKENS": "4000", "AGENT_BASE_URL": "http://127.0.0.1:1",
        "AGENT_API_KEY": "offline", "AGENT_MODEL": "offline", "AGENT_WORKSPACE": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)


def fixed_messages(size):
    messages = [{"role": "user", "content": ""}]
    messages[0]["content"] = "a" * (size - estimate_prompt_tokens(messages))
    assert estimate_prompt_tokens(messages) == size
    return messages


@pytest.mark.parametrize("mode", ["chat", "resume", "run"])
async def test_million_fixed_input_boundary(million, tmp_path, mode):
    scope = None
    if mode == "resume":
        store = SessionStore(tmp_path / "sessions")
        sid = store.new_session("task", workspace=tmp_path)
        scope = _session_scope(sid, store=store)
    config = Config.from_env(for_chat=mode != "run", session_scope=scope)
    limit = 992_000 if mode == "run" else 964_000
    assert config.context_token_budget == 1_000_000 and config.input_token_budget == limit
    assert config.context_safety_margin == 4_000
    assert config.budget_sources["context_token_budget"] == "进程环境 [AGENT_CONTEXT_TOKEN_BUDGET]"
    assert (config.output_token_reserve, config.max_output_tokens) == (
        (None, 4_000) if mode == "run" else (32_000, None)
    )
    stream = Mock(side_effect=AssertionError("不得发出请求"))
    context = SummaryContext(CompactPolicy(limit), stream)
    for size in (limit - 1, limit):
        messages = fixed_messages(size)
        assert await context(messages, []) == messages
    state = await run(fixed_messages(limit + 1)[0]["content"], tools=ToolRegistry(),
                      stream=stream, prepare_messages=context)
    stream.assert_not_called()
    assert state.stop_reason == "context_overflow" and state.step == 0
    assert state.tokens_in == state.tokens_out == 0


async def test_cancel_million_input_before_dispatch(million):
    config = Config.from_env(for_chat=True)
    limit = config.input_token_budget
    stream = Mock(side_effect=AssertionError("不得发出请求"))
    context = SummaryContext(CompactPolicy(limit), stream)
    ready = asyncio.Event()

    async def prepare(messages, tools):
        view = await context(messages, tools)
        ready.set()
        await asyncio.Event().wait()
        return view

    async with asyncio.timeout(5):
        task = asyncio.create_task(run(fixed_messages(limit)[0]["content"], tools=ToolRegistry(),
                                       stream=stream, prepare_messages=prepare))
        await ready.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    stream.assert_not_called()
