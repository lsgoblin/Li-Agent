"""用替身模型与运行时验证应用组装，不发起 API 请求。"""

from agent_ai.types import StreamEvent
from agent_core.state import AgentState
from coding_agent import app
from coding_agent.config import Config


async def test_app_injects_model_tools_and_limits(monkeypatch) -> None:
    config = Config(
        api_key="test-key",
        base_url="https://example.invalid",
        model="test-model",
        max_steps=7,
        no_progress_limit=2,
    )
    expected = AgentState(finished=True, stop_reason="done")

    async def fake_stream(messages, tools, *, api_key, base_url, model):
        assert messages == [{"role": "user", "content": "修复测试"}]
        assert {tool["function"]["name"] for tool in tools} == {"read", "edit", "bash"}
        assert (api_key, base_url, model) == (
            config.api_key, config.base_url, config.model
        )
        yield StreamEvent(kind="done")

    async def fake_run(task, *, stream, tools, max_steps, no_progress_limit):
        assert (max_steps, no_progress_limit) == (7, 2)
        events = [
            event
            async for event in stream(
                [{"role": "user", "content": task}], tools.schemas()
            )
        ]
        assert [event.kind for event in events] == ["done"]
        return expected

    monkeypatch.setattr(app, "stream_chat", fake_stream)
    monkeypatch.setattr(app, "run", fake_run)
    assert await app.run_task("修复测试", config) is expected
