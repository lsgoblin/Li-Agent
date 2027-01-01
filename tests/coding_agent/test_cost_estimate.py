"""按逐请求指标估算成本，模型响应和价格仅使用合成值。"""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coding_agent.host.main import app
from coding_agent.host.config import Config, ModelPricing, load_model_prices
from coding_agent.host.metrics import estimate_model_cost
from coding_agent.host.session.store import SessionStore
from test_retry_loopback import LoopbackModel, text_response


runner = CliRunner()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = tmp_path / "synthetic-home/.coding-agent/settings.json"
    settings.parent.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: settings.parent.parent)
    for name in ("AGENT_API_KEY", "AGENT_BASE_URL", "AGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return settings, SessionStore(tmp_path / "sessions")


def usage(prompt, output, read, write):
    return {"prompt_tokens": prompt, "completion_tokens": output,
            "cache_read_tokens": read, "cache_write_tokens": write}


def request(model, counts, purpose="main"):
    return {"model": model, "purpose": purpose, "elapsed": 0.1,
            "outcome": "stop" if counts is not None else "http_500", "usage": counts}


@pytest.mark.parametrize(("counts", "pricing", "expected"), [
    (None, ModelPricing("USD", 1000, {}), "用量缺失"),
    (usage(100, 5, 0, 0), None, "模型未配置单价"),
    (usage(100, 5, 0, None), ModelPricing("USD", 1000, {}), "缓存拆分缺失"),
    (usage(100, 5, None, 0), ModelPricing("USD", 1000, {}), "缓存拆分缺失"),
    (usage(100, 0, 20, 30), ModelPricing("USD", 1000, {"input": Decimal(0)}), "单价缺失 cacheRead/cacheWrite"),
])
def test_missing_is_unknown(counts, pricing, expected):
    amount, priced, missing = estimate_model_cost([request("test-model", counts)], pricing)
    assert amount is None and priced == 0 and missing == {expected: 1}


def test_zero_prompt_can_price_only_output_and_known_zero_rates_are_valid():
    metrics = [request("test-model", usage(0, 20, None, None))]
    assert estimate_model_cost(metrics, ModelPricing("CNY", 100, {"output": Decimal("1.6")})) == (
        Decimal("0.32"), 1, {},
    )
    assert estimate_model_cost(metrics, ModelPricing("CNY", 100, {"output": Decimal(0)})) == (
        Decimal(0), 1, {},
    )


def test_usage_command_prices_a_mixed_session_by_model_and_currency(isolated):
    settings, store = isolated
    settings.write_text(json.dumps({"models": {
        "alpha": {"pricing": {"currency": "USD", "perTokens": 1000, "input": "1.5",
                              "output": 4, "cacheRead": 0.2, "cacheWrite": "2"}},
        "beta": {"pricing": {"currency": "EUR", "perTokens": 100, "output": 2}},
        "gamma": {"pricing": {"currency": "USD", "perTokens": 1, "input": "0.03"}},
    }}), encoding="utf-8")
    sid = store.new_session("local data", workspace=settings.parent.parent)
    for item in (
        request("alpha", usage(1000, 100, 300, 200)),
        request("alpha", usage(100, 50, 0, 0), purpose="summary"),
        request("alpha", None),  # 无报告用量的失败尝试
        request("beta", usage(0, 50, None, None), purpose="branch_summary"),
        request("gamma", usage(1, 0, 0, 0)),
        request("unpriced", usage(20, 4, 0, 0)),
    ):
        store.record_metrics(sid, item)
    path = store.root / f"{sid}.jsonl"
    before = path.read_bytes()
    result = runner.invoke(app, ["usage", sid])
    assert result.exit_code == 0, result.output
    assert "1.96 USD" in result.output and "覆盖 2/3 请求" in result.output
    assert "用量缺失 1 请求" in result.output and "模型未配置单价 1 请求" in result.output
    assert "估算覆盖 4/6" in result.output
    assert "按币种估算小计（仅覆盖请求） 1 EUR / 1.99 USD" in result.output
    assert path.read_bytes() == before


def test_legacy_session_without_request_metrics_does_not_show_zero_cost(isolated):
    settings, store = isolated
    sid = store.new_session("local data", workspace=settings.parent.parent)
    state = store.load(sid)
    state.tokens_in, state.tokens_out = 111, 22
    store.append_step(sid, state)
    result = runner.invoke(app, ["usage", sid, "--sessions-dir", str(store.root)])
    assert result.exit_code == 0
    assert "估算覆盖 0/0" in result.output and "费用估算未知" in result.output
    assert "↑? ↓?" in result.output


@pytest.mark.parametrize(("patch", "field"), [
    ({"currency": "secret-not-a-currency"}, "currency"),
    ({"perTokens": 0}, "perTokens"),
    ({"perTokens": True}, "perTokens"),
    ({"input": True}, "input"),
    ({"output": "NaN"}, "output"),
    ({"cacheRead": -0.25}, "cacheRead"),
    ({"cacheWrite": "secret-malformed-rate"}, "cacheWrite"),
])
def test_invalid_price_reports_only_field_and_does_not_break_runtime_config(isolated, monkeypatch, patch, field):
    settings, _ = isolated
    settings.write_text(json.dumps({"models": {"test-model": {
        "pricing": dict({"currency": "USD", "perTokens": 1000}, **patch)
    }}}), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load_model_prices()
    assert field in str(error.value) and str(settings) in str(error.value)
    assert "secret-" not in str(error.value)
    monkeypatch.setenv("AGENT_API_KEY", "synthetic-price-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    assert Config.from_env().model_catalog == ("test-model",)


def test_json_decimal_price_is_parsed_exactly(isolated):
    settings, _ = isolated
    amount = "0.000000012345678901234567891"
    settings.write_text('{"models":{"priced":{"pricing":{"currency":"USD","perTokens":1000,"input":'
                        + amount + '}}}}', encoding="utf-8")
    assert load_model_prices()["priced"].rates["input"] == Decimal(amount)


def test_unrepresentably_small_nonzero_estimate_is_not_displayed_as_zero(isolated):
    settings, store = isolated
    settings.write_text('{"models":{"priced":{"pricing":'
                        '{"currency":"USD","perTokens":1,"output":"1e-1000030"}}}}', encoding="utf-8")
    sid = store.new_session("local data", workspace=settings.parent.parent)
    store.record_metrics(sid, request("priced", usage(0, 1, None, None)))
    result = runner.invoke(app, ["usage", sid])
    assert result.exit_code == 2
    assert "成本超出可估算" in result.stderr and "估算小计" not in result.output


def test_usage_from_loopback_and_completed_resume_counts_one_request(isolated, monkeypatch):
    settings, store = isolated
    settings.write_text(json.dumps({"models": {"test-model": {"pricing": {
        "currency": "USD", "perTokens": 1000, "input": "1.5",
        "output": "4", "cacheRead": "0.2", "cacheWrite": "2"
    }}}}), encoding="utf-8")
    response = text_response("synthetic response")
    response["chunks"].append({**response["chunks"][-1], "choices": [], "usage": {
        "prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
        "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 200}
    }})
    with LoopbackModel([response]) as api:
        monkeypatch.setenv("AGENT_API_KEY", "synthetic-price-key")
        monkeypatch.setenv("AGENT_BASE_URL", api.base_url)
        monkeypatch.setenv("AGENT_MODEL", "test-model")
        result = runner.invoke(app, ["run", "--json", "synthetic task"])
        assert result.exit_code == 0
        sid = json.loads(result.stdout.splitlines()[-1])["session_id"]
        priced = runner.invoke(app, ["usage", sid])
        reopened = runner.invoke(app, ["resume", sid, "--json"])
        after_resume = runner.invoke(app, ["usage", sid])
    assert len(api.requests) == 1 and reopened.exit_code == 0
    assert len(store.metrics(sid)) == 1 and store.load(sid).tokens_in == 1000
    assert priced.exit_code == after_resume.exit_code == 0
    assert priced.stdout == after_resume.stdout
    assert "1.61 USD" in priced.stdout and "估算覆盖 1/1" in priced.stdout
