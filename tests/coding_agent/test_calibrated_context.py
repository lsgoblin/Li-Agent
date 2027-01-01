"""按模型估算、样本隔离及本地预算边界。"""

import asyncio
from dataclasses import replace

import pytest

from agent_ai.types import StreamEvent, Usage
from agent_core.state import AgentState
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext, compact
from coding_agent.host.view import estimate_prompt_tokens
from coding_agent.host.extensions import ExtensionRuntime
from coding_agent.host.images import IMAGE_TOKEN_ESTIMATE
from coding_agent.host.session.store import SessionStore


MODEL = "DeepSeek-V4.1-Flash"
POLICY = CompactPolicy(64_000, model=MODEL, endpoint_digest=b"first")
TASK = {"role": "user", "content": "核对以下记录。" * 100}
TOOLS = [{"type": "function", "function": {"name": "read"}}]


def test_exact_model_and_high_density_fallback():
    legacy = estimate_prompt_tokens([TASK], tools=TOOLS)
    for model in ("", MODEL + "-other", "unknown"):
        assert replace(POLICY, model=model).estimate_with_source([TASK], TOOLS) == (legacy, "local")
    est, source = POLICY.estimate_with_source([TASK], TOOLS)
    assert source == "calibrated" and 0 < est < legacy
    dense = [{"role": "user", "content": "a1" * 10_000}]
    assert POLICY.estimate(dense, []) >= 20_000
    image = {"name": "a.png", "mime": "image/png", "size": 512, "sha256": "a" * 64}
    attached = [{**TASK, "images": [image]}]
    cost = POLICY.estimate(attached, TOOLS)
    assert cost >= est + IMAGE_TOKEN_ESTIMATE
    image["data"] = "a" * 100_000
    assert POLICY.estimate(attached, TOOLS) == cost


def test_prefix_is_bound_to_model_endpoint_tools_and_prior_history():
    context = SummaryContext(POLICY, None)
    context.observe_request([TASK], TOOLS, 55)
    policy = context.main_policy
    suffix = [{"role": "assistant", "content": "text" * 300}]
    added = POLICY.estimate(suffix, []) - POLICY.estimate([], []) + 1
    assert policy.estimate_with_source([TASK, *suffix], TOOLS) == (55 + added, "prefix_usage")
    assert replace(policy, endpoint_digest=b"second").estimate([TASK], TOOLS) == POLICY.estimate([TASK], TOOLS)
    assert replace(policy, model="other").estimate([TASK], TOOLS) == estimate_prompt_tokens([TASK], tools=TOOLS)
    assert policy.estimate([TASK], []) == POLICY.estimate([TASK], [])
    assert policy.estimate_with_source([{**TASK, "content": "different"}], TOOLS)[1] == "calibrated"
    context.restore(AgentState(messages=[TASK]))
    assert context.main_policy.sample is None
    for invalid in (None, True, 0, -1, "1"):
        context.observe_request([TASK], TOOLS, 55)
        context.observe_request([TASK], TOOLS, invalid)
        assert context.main_policy.sample is None


def test_reappearing_sent_prefix_and_exact_boundary():
    first = {"role": "user", "content": "task"}
    previous = [first, {"role": "assistant", "content": "a1" * 1000}]
    latest = {"role": "user", "content": "next"}
    context = SummaryContext(POLICY, None)
    context.observe_request(previous, TOOLS, 500)
    size = context.main_policy.estimate([*previous, latest], TOOLS)
    policy = replace(context.main_policy, input_token_budget=size)
    raw = [first, {"role": "assistant", "content": "old"}, previous[1], latest]
    assert compact(raw, policy, tools=TOOLS) == [*previous, latest]
    assert compact(raw, replace(policy, input_token_budget=size - 1), tools=TOOLS) == [first, latest]
    fixed = POLICY.estimate([TASK], TOOLS)
    assert compact([TASK], replace(POLICY, input_token_budget=fixed), tools=TOOLS) == [TASK]
    with pytest.raises(OverflowError):
        compact([TASK], replace(POLICY, input_token_budget=fixed - 1), tools=TOOLS)


async def test_extension_rechecks_changed_prefix_against_same_model_policy():
    limit = POLICY.estimate([TASK], TOOLS)
    context = SummaryContext(replace(POLICY, input_token_budget=limit), None)
    original = [{"role": "user", "content": "original"}]
    context.observe_request(original, TOOLS, 1)
    runtime = ExtensionRuntime(transforms=[lambda _: [TASK], lambda _: [{**TASK, "content": TASK["content"] + "!"}]])
    result = await runtime.transform(original, budget=limit, tools=TOOLS, policy=context.main_policy)
    assert result == [TASK] and len(runtime.diagnostics) == 1


@pytest.mark.parametrize("mode", ["duplicate", "missing", "failure", "cancel", "invalid"])
async def test_unusable_responses_do_not_seed_prefix(mode, tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_DEEPSEEK_TOKENIZER_DIR", raising=False)
    store = SessionStore(tmp_path / "sessions")
    config = Config(workspace=str(tmp_path), api_key="offline", model=MODEL,
                    base_url="http://127.0.0.1:1", no_skills=True, max_steps=2)
    observed = []
    original = SummaryContext.observe_request

    def capture(self, messages, tools, tokens):
        original(self, messages, tools, tokens)
        observed.append(self.main_policy.sample)

    async def stream(*args, **kwargs):
        if mode != "missing":
            yield StreamEvent("usage", usage=Usage(100, 1))
        if mode == "duplicate":
            yield StreamEvent("usage", usage=Usage(100, 1))
        if mode == "failure":
            raise ValueError("interrupted")
        if mode == "cancel":
            raise asyncio.CancelledError
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="tool_calls" if mode == "invalid" else "stop")

    monkeypatch.setattr(SummaryContext, "observe_request", capture)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    if mode == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await app.run_task("task", config, store=store)
    else:
        await app.run_task("task", config, store=store)
    assert observed == ([None] if mode in ("missing", "duplicate") else [])
    request = store.last_request(store.list_sessions()[0])
    assert request["context_trace"]["sent_source"] == "calibrated"
    assert sum(request["context_breakdown"].values()) == request["input_estimate"]
