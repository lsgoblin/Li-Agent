"""可选分词资源缺失时也要覆盖安全回退。"""

from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path

import pytest

from agent_ai.tokenization import FLASH, FlashCounter, _assets
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext, compact
from evals.token_baseline import TOOLS, cases, history


TASK = {"role": "user", "content": "请核对结果"}
BASE = CompactPolicy(model=FLASH)


@pytest.fixture
def policy():
    directory = Path(os.getenv("AGENT_DEEPSEEK_TOKENIZER_DIR") or "output/deepseek-v41-tokenizer-3bd368ab")
    if not directory.is_dir():
        pytest.skip("未提供官方分词文件")
    pytest.importorskip("tokenizers")
    pytest.importorskip("jinja2")
    return replace(BASE, counter=FlashCounter(directory, None))


def test_opt_in_and_invalid_files(monkeypatch, tmp_path):
    config = Config(api_key="test", base_url="https://example.invalid", model=FLASH)
    monkeypatch.delenv("AGENT_DEEPSEEK_TOKENIZER_DIR", raising=False)
    assert app.requests.context_policy(config).counter is None
    monkeypatch.setenv("AGENT_DEEPSEEK_TOKENIZER_DIR", str(tmp_path))
    assert app.requests.context_policy(replace(config, model=FLASH + "-other")).counter is None
    for file in ("chat_template.jinja", "tokenizer.json"):
        (tmp_path / file).write_text("invalid")
        policy = app.requests.context_policy(config)
        assert policy.counter is not None
        assert policy.estimate_with_source([TASK], TOOLS) == BASE.estimate_with_source([TASK], TOOLS)


def test_fallback_for_unsupported_inputs(policy):
    image = {**TASK, "images": [{"name": "a", "size": 1, "mime": "image/png", "sha256": "a" * 64}]}
    bad = {"role": "assistant", "tool_calls": [{"function": {"name": "read", "arguments": "{"}}]}
    for messages in ([image], [TASK, bad]):
        assert policy.estimate_with_source(messages, TOOLS) == BASE.estimate_with_source(messages, TOOLS)
    unsupported = replace(policy, counter=FlashCounter(policy.counter.directory, "minimal"))
    assert unsupported.estimate_with_source([TASK], TOOLS)[1] == "calibrated"
    assert policy.estimate_with_source([TASK], TOOLS)[1] == "tokenizer"


def test_template_boundaries_and_cache(policy, monkeypatch):
    template, tokenizer = _assets(policy.counter.directory)
    encoded = []
    original = tokenizer.encode_batch_fast

    def track(texts, **kwargs):
        encoded.extend(texts)
        return original(texts, **kwargs)

    monkeypatch.setattr(tokenizer, "encode_batch_fast", track)
    messages = [{"role": "system", "content": "rules"},
                {**TASK, "content": "行 a1\r\nexample\n中文\n123\n" * 2500}]
    for extra in ([], [{"role": "assistant", "content": "ok"}, TASK]):
        view = messages + extra
        prompt = template.render(messages=view, tools=TOOLS, add_generation_prompt=True)
        expected = len(tokenizer.encode(prompt, add_special_tokens=False))
        assert policy.estimate_with_source(view, TOOLS) == (expected, "tokenizer")
        if extra:
            assert encoded and all(len(part) < 100 for part in encoded)
        encoded.clear()
        assert policy.estimate(view, TOOLS) == expected and not encoded


def test_prefix_tools_edit_and_compaction(policy):
    messages = history("chinese", 1, 4, 1000)
    before = deepcopy(messages)
    context = SummaryContext(policy, None)
    previous = messages[:-2]
    context.observe_request(previous, TOOLS, policy.estimate(previous, TOOLS) + 7)
    current = context.main_policy
    assert current.estimate_with_source(messages, TOOLS) == (policy.estimate(messages, TOOLS) + 7, "prefix_tokenizer")
    assert current.estimate_with_source(messages, [])[1] == "tokenizer"
    assert current.estimate_with_source([TASK, *messages[1:]], TOOLS)[1] == "tokenizer"
    assert replace(current, endpoint_digest=b"other").estimate_with_source(messages, TOOLS)[1] == "tokenizer"
    changed = replace(current, counter=FlashCounter(policy.counter.directory, "max"))
    assert changed.estimate_with_source(messages, TOOLS)[1] == "tokenizer"
    target = messages[:1] + messages[-4:]
    limit = policy.estimate(target, TOOLS)
    assert compact(messages, replace(current, input_token_budget=limit), tools=TOOLS) == target
    assert compact(messages, replace(current, input_token_budget=limit - 1), tools=TOOLS) == target[:1] + target[-2:]
    assert messages == before


def test_official_reference_cases(policy):
    rows = {k: v for k, v in cases() if "image_meta" not in k}
    # 独立官方 Python 编码器的整段参考值，顺序为冷启动、追加、裁剪、摘要。
    expected = {
        "calibration/chinese": (461, 631, 461, 478),
        "calibration/code": (486, 681, 486, 503),
        "calibration/arguments": (537, 783, 537, 554),
        "calibration/escaped": (717, 1143, 717, 734),
        "calibration/dense": (870, 1449, 870, 887),
        "holdout/chinese": (461, 631, 461, 478),
        "holdout/code": (502, 713, 502, 519),
        "holdout/arguments": (509, 727, 509, 526),
        "holdout/escaped": (741, 1191, 741, 758),
        "holdout/dense": (870, 1449, 870, 887),
    }
    for name, counts in expected.items():
        for stage, n in zip(("cold", "append", "trim", "summary"), counts, strict=True):
            assert policy.estimate_with_source(rows[f"{name}/{stage}"], TOOLS) == (n, "tokenizer")
