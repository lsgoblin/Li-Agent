"""真实 API 验证应用默认组装、固定输入预算及输出上限。"""

import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest

from coding_agent import app
from coding_agent.core.context import estimate_prompt_tokens, group_messages


@pytest.fixture
def context_config(api_config, tmp_path, monkeypatch):
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "home")
    return replace(
        api_config, workspace=str(tmp_path), no_skills=True, skill_paths=(), discovery_tools=False,
        use_summary=True, max_steps=3, max_output_tokens=4000, context_safety_margin=4000,
    )


async def test_live_app_compacts_with_a_fixed_budget(context_config, tmp_path, monkeypatch):
    (tmp_path / "note.txt").write_text("x" * 15000, encoding="utf-8")
    config = replace(context_config, no_progress_limit=10, context_token_budget=32_000)
    requests = []
    summaries = []
    reported = [0, 0]
    real_stream = app.stream_chat

    async def observed_stream(messages, schemas, **kwargs):
        (requests if schemas else summaries).append(deepcopy(messages))
        assert kwargs["max_tokens"] == config.max_output_tokens
        assert estimate_prompt_tokens(messages, tools=schemas) <= config.input_token_budget
        group_messages(messages)
        response = real_stream(messages, schemas, **kwargs)
        try:
            async for event in response:
                if event.kind == "usage" and event.usage is not None:
                    reported[0] += event.usage.prompt_tokens
                    reported[1] += event.usage.completion_tokens
                yield event
        finally:
            await response.aclose()

    monkeypatch.setattr(app, "stream_chat", observed_stream)
    task = (
        'For at least 10 turns, call read with exactly these arguments: '
        '{"path":"note.txt","offset":1,"limit":1}. '
        "Make exactly ONE read call per response and wait for its result. "
        "Never change the arguments. Do not give a final answer before "
        "10 calls have completed, even if the contents are unchanged."
    )
    async with asyncio.timeout(120):
        state = await app.run_task(task, config)
    assert not state.finished
    assert state.stop_reason == "max_steps"
    assert state.step == len(requests) == 3
    groups = group_messages(state.messages)
    assert len(groups) == 4
    assert len(summaries) == 1
    assert state.summary and state.summary_until == 3
    assert state.summary_error == ""
    assert requests[0][0] == requests[1][0] == requests[2][0]
    assert requests[2][0]["role"] == "system"
    assert requests[2][1] == state.messages[0]
    assert requests[2][2]["role"] == "user"
    assert state.summary in requests[2][2]["content"]
    assert requests[2][3:] == groups[2]
    assert len(requests[2][1:]) < len(state.messages[:-2])
    assert state.messages[:len(requests[1][1:])] == requests[1][1:]
    assert groups[-1][0]["tool_calls"][0]["function"]["name"] == "read"
    assert (state.tokens_in, state.tokens_out) == tuple(reported)
    assert 0 < state.tokens_out <= config.max_output_tokens * (state.step + len(summaries))


async def test_live_app_preserves_a_large_tool_result_and_stops(context_config, tmp_path):
    (tmp_path / "large.txt").write_text("x" * 8000, encoding="utf-8")
    task = "Call read exactly once for large.txt. After its result, reply with exactly READ-RECORDED."
    config = replace(context_config, context_token_budget=16_000)
    async with asyncio.timeout(120):
        state = await app.run_task(task, config)
    assert not state.finished
    assert state.stop_reason == "context_overflow"
    assert state.step == 1
    assert [message["role"] for message in state.messages] == ["user", "assistant", "tool"]
    assert len(group_messages(state.messages)) == 2
    assert "x" * 100 in state.messages[-1]["content"]
    assert state.tokens_in > 0
    assert 0 < state.tokens_out <= config.max_output_tokens
    async with asyncio.timeout(120):
        recovered = await app.resume_task(state.session_id, config, recover_context=True)
    assert recovered.finished and recovered.step == 2
    assert recovered.messages[:-1] == state.messages
    assert recovered.messages[-1]["content"].strip() == "READ-RECORDED"
    assert recovered.tokens_in > state.tokens_in and recovered.tokens_out > state.tokens_out


async def test_live_project_rules_reload_between_turns(api_config, tmp_path, monkeypatch):
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "home")
    config = replace(api_config, workspace=str(tmp_path), use_summary=False)
    rules = tmp_path / ".AGENTS.md"
    rules.write_text("When asked for the project code, reply with exactly PINE-591.", encoding="utf-8")
    events = []
    first = await app.run_task("What is the project code?", config, on_event=events.append)
    assert first.finished and first.messages[-1]["content"].strip() == "PINE-591"
    assert next(e for e in events if e.kind == "turn_start").data["rule_files"] == (rules.as_posix(),)

    rules.write_text("When asked for the project code, reply with exactly OAK-372.", encoding="utf-8")
    second = await app.submit_turn(first.session_id, "What is the current project code?", config)
    assert second.finished and second.messages[-1]["content"].strip() == "OAK-372"
    assert second.messages[:len(first.messages)] == first.messages
    assert all(message["role"] != "system" for message in second.messages)
