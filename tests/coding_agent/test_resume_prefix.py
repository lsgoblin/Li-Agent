"""Synthetic restart comparison. Token counts and common prefixes are local proxies."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent, Usage
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.view import group_messages
from coding_agent.host.session.store import SessionStore
from evals.token_baseline import history, TOOLS


FLASH = "DeepSeek-V4.1-Flash"


def checkpoint(tmp_path, policy, messages, tokens):
    store = SessionStore(tmp_path)
    key = store.new_session(messages[0]["content"])
    state = store.load(key)
    state.messages = messages
    state.step = (len(messages) - 1) // 2
    state.tokens_in = tokens
    manager = SummaryContext(policy, None)
    manager.observe_request(messages[:-2], TOOLS, tokens)
    manager.flush(state)
    store.append_step(key, state)
    return manager, SessionStore(tmp_path).load(key)


def test_restored_measurement_requires_original_scope_and_prefix(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_DEEPSEEK_TOKENIZER_DIR", raising=False)
    messages = history("code", 0)
    from coding_agent.host import runtime as app
    from coding_agent.host.config import Config, ModelProfile

    config = Config(model=FLASH, api_key="offline", base_url="http://127.0.0.1:1")
    policy = app.requests.context_policy(config)
    changed = replace(config, model_profiles={FLASH: ModelProfile(reasoning_effort="high")})
    _, state = checkpoint(tmp_path, policy, messages, 123)
    for candidate in (policy, replace(policy, model="other"), replace(policy, endpoint_digest=b"2"),
                      app.requests.context_policy(changed)):
        restored = SummaryContext(candidate, None)
        restored.restore(state)
        source = restored.main_policy.estimate_with_source
        assert (source(messages, TOOLS)[1] == "prefix_usage") == (candidate == policy)
        assert source(messages, [*TOOLS, *TOOLS])[1] != "prefix_usage"
        assert source(history("code", 1), TOOLS)[1] != "prefix_usage"
        assert source(messages[:1], TOOLS)[1] != "prefix_usage"
    for invalid in (None, {}, {**state.prompt_sample, "tokens": 1}):
        restored = SummaryContext(policy, None)
        restored.restore(replace(state, prompt_sample=invalid))
        assert restored.main_policy.sample is None


async def test_restart_preserves_summary_threshold_without_assets(tmp_path):
    messages = history("code", 0, groups=6, size=6000)
    policy = CompactPolicy(18000, model=FLASH)
    continuous, state = checkpoint(tmp_path, policy, messages, 9266)
    restart = SummaryContext(policy, None)
    restart.restore(state)
    assert await continuous(messages, TOOLS) == await restart(state.messages, TOOLS) == messages
    assert continuous.trace == restart.trace and restart.trace["summary"] == "not_needed"
    assert restart.trace["estimate"] < 18000 < policy.estimate(messages, TOOLS)


async def test_same_history_budget_and_summary_cache(tmp_path):
    directory = Path("output/deepseek-v41-tokenizer-3bd368ab")
    if not directory.is_dir():
        pytest.skip("optional tokenizer files missing")
    pytest.importorskip("tokenizers")
    pytest.importorskip("jinja2")
    module = pytest.importorskip("agent_ai.tokenization")
    _message = module._message
    template, tokenizer = module._assets(directory)

    def encode(view, tools=TOOLS):
        prompt = template.render(messages=[_message(m) for m in view], tools=tools or None,
                                 reasoning_effort=None, add_generation_prompt=True)
        return tokenizer.encode(prompt, add_special_tokens=False).ids

    messages = history("code", 0, groups=6, size=6000)
    original = deepcopy(messages)
    previous, full = encode(messages[:-2]), encode(messages)
    policy = CompactPolicy(18000, model=FLASH)
    continuous, state = checkpoint(tmp_path, policy, messages, len(previous))
    restart = SummaryContext(policy, None)
    restart.restore(state)
    summary = "Archived inspection complete. Reply only OK. Do not call tools."

    async def simulate(request, tools):
        assert not tools and "inspect_record" in request[-1]["content"]
        yield StreamEvent("text_delta", text=summary)
        yield StreamEvent("usage", usage=Usage(len(encode(request, [])), len(tokenizer.encode(summary).ids)))
        yield StreamEvent("done", finish_reason="stop")

    cold = SummaryContext(policy, simulate)
    cold.restore(replace(state, prompt_sample=None))
    for name, manager in (("continuous", continuous), ("restart", restart), ("cold", cold)):
        view = await manager(state.messages, TOOLS)
        group_messages(view)
        sent = encode(view)
        common = next((i for i, (a, b) in enumerate(zip(previous, sent)) if a != b),
                      min(len(previous), len(sent)))
        print(name, manager.trace["estimate"], len(full), manager.trace["summary"],
              common, len(sent) - common, manager.usage.prompt_tokens, manager.usage.completion_tokens)
        assert view[0] == messages[0] and view[-2:] == messages[-2:]
        if manager is cold:
            assert manager.trace["summary"] == "applied" and summary in view[1]["content"]
            assert common < len(previous) // 2
            assert view[2:] == messages[manager.summary_until:]
            manager.flush(state)
            restored = SummaryContext(policy, None)
            restored.restore(state)
            assert await restored(state.messages, TOOLS) == view
            assert not restored.usage.prompt_tokens
        else:
            assert view == original and manager.trace["summary"] == "not_needed"
            assert abs(manager.trace["estimate"] - len(full)) < abs(policy.estimate(messages, TOOLS) - len(full))
            assert common > len(previous) * .95
    assert continuous.trace == restart.trace and state.messages == original


async def test_app_resume_reuses_only_confirmed_prompt(tmp_path, monkeypatch):
    from coding_agent.host import runtime as app
    from coding_agent.host.config import Config

    monkeypatch.delenv("AGENT_DEEPSEEK_TOKENIZER_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    config = Config(workspace=str(tmp_path), api_key="offline", model=FLASH,
                    base_url="http://127.0.0.1:1", no_skills=True, max_steps=1)
    store = SessionStore(tmp_path / "sessions")
    (tmp_path / "note.txt").write_text("test")

    async def stream(messages, schemas, **kwargs):
        if messages[-1]["role"] == "user":
            yield StreamEvent("tool_call", tool_name="read", tool_call_id="read1",
                              tool_args_raw='{"path":"note.txt"}')
            yield StreamEvent("usage", usage=Usage(530, 20))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="OK")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("read note.txt", config, store=store)
    assert state.stop_reason == "max_steps"
    reopened = SessionStore(tmp_path / "sessions")
    result = await app.resume_task(state.session_id, replace(config, max_steps=2), store=reopened)
    assert reopened.last_request(state.session_id)["context_trace"]["source"] == "prefix_usage"
    assert result.tokens_in == 530 and reopened.load(state.session_id).prompt_sample is None


async def test_live_prefix_cache_comparison(api_config, tmp_path):
    """Explicit opt-in only. No tools executed, no content printed."""
    import os
    from coding_agent.host import runtime as app

    if os.getenv("LI_RUN_CACHE_PROBE") != "1" or api_config.model != FLASH:
        pytest.skip("requires opt-in and Flash")
    raw = app.requests.configured_stream(replace(api_config, max_output_tokens=2048))

    async def measured(label, messages, tools):
        usage = None
        async for event in raw(messages, tools):
            if event.kind == "usage":
                usage = event.usage
            yield event
        assert usage is not None
        hit = usage.cache_read_tokens
        miss = None if hit is None else usage.prompt_tokens - hit
        print(label, "input/hit/miss/output", usage.prompt_tokens, hit, miss, usage.completion_tokens)

    async def probe(label, view):
        tokens = finish = None
        async for event in measured(label, view, TOOLS):
            if event.kind == "usage":
                tokens = event.usage.prompt_tokens
            if event.kind == "done":
                finish = event.finish_reason
        assert finish == "stop" and tokens
        return tokens

    messages = history("code", 0, groups=6, size=6000)
    policy = CompactPolicy(18000, model=FLASH)
    tokens = await probe("seed", messages[:-2])
    continuous, state = checkpoint(tmp_path, policy, messages, tokens)
    restart = SummaryContext(policy, None)
    restart.restore(state)
    original = await continuous(messages, TOOLS)
    assert original == await restart(state.messages, TOOLS) == messages
    await probe("continuous", original)
    await probe("restart", await restart(state.messages, TOOLS))
    cold = SummaryContext(policy, lambda view, tools: measured("summary", view, tools))
    cold.restore(replace(state, prompt_sample=None))
    rewritten = await cold(state.messages, TOOLS)
    assert cold.trace["summary"] == "applied"
    group_messages(rewritten)
    assert rewritten[0] == messages[0] and rewritten[-2:] == messages[-2:]
    await probe("rewritten", rewritten)


def test_new_interpreter_reads_sample(tmp_path):
    import subprocess
    import sys

    messages = history("code", 0)
    manager, state = checkpoint(tmp_path, CompactPolicy(model=FLASH), messages, 234)
    expected = manager.main_policy.estimate(messages, TOOLS)
    code = """
import sys
FLASH = "DeepSeek-V4.1-Flash"
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.session.store import SessionStore
from evals.token_baseline import TOOLS
state = SessionStore(sys.argv[1]).load(sys.argv[2])
ctx = SummaryContext(CompactPolicy(model=FLASH), None)
ctx.restore(state)
print(*ctx.main_policy.estimate_with_source(state.messages, TOOLS))
"""
    result = subprocess.check_output([sys.executable, "-c", code, str(tmp_path), state.session_id],
                                     text=True, timeout=15)
    assert result.strip() == f"{expected} prefix_usage"
