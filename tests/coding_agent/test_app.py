"""检查应用组装与真实上下文策略，不构造模型响应。"""

from copy import deepcopy

import pytest

from agent_core.state import AgentState
from coding_agent.host import runtime as app
from coding_agent.host.config import Config


async def test_app_injects_model_tools_and_limits(monkeypatch, tmp_path) -> None:
    config = Config(
        api_key="test-key",
        base_url="https://example.invalid",
        model="test-model",
        max_steps=7,
        no_progress_limit=2,
        use_summary=False,
        workspace=str(tmp_path),
        session_dir=str(tmp_path / "sessions"),
    )
    expected = AgentState(finished=True, stop_reason="done")
    captured = {}

    async def capture_request(messages, tools, **kwargs):
        captured.update(kwargs)
        if False:
            yield

    monkeypatch.setattr(app.requests, "stream_chat", capture_request)

    async def fake_run(task, *, stream, tools, max_steps, max_retries, no_progress_limit, prepare_messages,
                       initial_state, on_checkpoint, before_tools, on_event):
        assert initial_state.messages == [{"role": "user", "content": task}]
        assert initial_state.session_id
        expected.session_id = initial_state.session_id
        assert callable(on_checkpoint) and callable(before_tools)
        assert callable(on_event)  # 应用内部始终记录执行片段指标。
        assert (max_steps, no_progress_limit) == (7, 2)
        assert max_retries == config.model_max_retries
        assert callable(stream)
        schemas = tools.schemas()
        assert {tool["function"]["name"] for tool in schemas} == {"read", "edit", "bash", "write"}
        messages = [
            {"role": "user", "content": task},
            {"role": "assistant", "content": "x" * config.input_token_budget},
            {"role": "assistant", "content": "最新进展", "reasoning_content": "已核对"},
        ]
        original = deepcopy(messages)
        prepared = await prepare_messages(messages, schemas)
        assert prepared[0]["role"] == "system"
        assert tmp_path.as_posix() in prepared[0]["content"]
        assert prepared[1:] == [messages[0], messages[-1]]
        assert messages == original
        async for _ in stream(prepared, schemas):
            pass
        assert captured == {
            "api_key": config.api_key, "base_url": config.base_url,
            "model": config.model, "max_tokens": config.max_output_tokens,
        }
        with pytest.raises(OverflowError):
            await prepare_messages([{"role": "user", "content": "x" * config.input_token_budget}], schemas)
        return expected

    monkeypatch.setattr(app, "run", fake_run)
    assert await app.run_task("修复测试", config) is expected


async def test_app_stops_an_oversized_initial_request_without_model_call(tmp_path):
    config = Config(model="test-model",
        api_key="unused", base_url="http://127.0.0.1:1",
        context_token_budget=8001,
        workspace=str(tmp_path),
        session_dir=str(tmp_path / "sessions"),
    )
    state = await app.run_task("检查文件", config)
    assert not state.finished
    assert state.stop_reason == "context_overflow"
    assert state.step == 0
    assert state.tokens_in == state.tokens_out == 0
    assert state.messages == [{"role": "user", "content": "检查文件"}]
