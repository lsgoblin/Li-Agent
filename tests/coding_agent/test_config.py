"""配置只由编程助手应用读取。"""

import pytest

from coding_agent.config import Config


def test_config_explicit_connection_and_runtime_defaults() -> None:
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key")
    assert config.base_url == "http://127.0.0.1:1"
    assert config.model == "test-model"
    assert config.max_steps > 0
    assert config.no_progress_limit >= 2
    assert config.context_token_budget == 40_000
    assert config.max_output_tokens == config.context_safety_margin == 4_000
    assert config.input_token_budget == 32_000
    assert config.api_key not in repr(config)
    assert config.use_summary is True


def test_config_requires_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """没有 .env 也没有环境变量时必须报错。"""
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError):
        Config.from_env()


def test_config_reads_bash_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_BASH_PATH", " D:/Git/bin/bash.exe ")
    monkeypatch.setenv("AGENT_BASH_FALLBACK_ENCODING", " gbk ")
    config = Config.from_env()
    assert config.bash_path == "D:/Git/bin/bash.exe"
    assert config.bash_fallback_encoding == "gbk"


@pytest.mark.parametrize("encoding", ["not-a-codec", "base64"])
def test_config_rejects_invalid_bash_encoding(encoding):
    with pytest.raises(ValueError, match="AGENT_BASH_FALLBACK_ENCODING"):
        Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key", bash_fallback_encoding=encoding)


@pytest.mark.parametrize("field,value", [
    ("context_token_budget", 0),
    ("context_token_budget", True),
    ("context_token_budget", "40000"),
    ("max_output_tokens", 0),
    ("max_output_tokens", False),
    ("max_output_tokens", 1.5),
    ("context_safety_margin", -1),
    ("context_safety_margin", True),
])
def test_config_rejects_invalid_context_values(field, value):
    with pytest.raises(ValueError, match=field):
        Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key", **{field: value})


@pytest.mark.parametrize("budget", [7999, 8000])
def test_config_requires_positive_input_budget(budget):
    with pytest.raises(ValueError, match="context_token_budget"):
        Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key", context_token_budget=budget)


def test_config_allows_zero_safety_margin():
    config = Config(base_url="http://127.0.0.1:1", model="test-model",
        api_key="test-key", context_token_budget=5000,
        max_output_tokens=4000, context_safety_margin=0,
    )
    assert config.input_token_budget == 1000


def test_config_reads_context_budget_from_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", " 20000 ")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "3000")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "1000")
    config = Config.from_env()
    assert config.context_token_budget == 20_000
    assert config.max_output_tokens == 3000
    assert config.context_safety_margin == 1000
    assert config.input_token_budget == 16_000


def test_config_rejects_non_integer_environment_budget(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "not-an-integer")
    with pytest.raises(ValueError):
        Config.from_env()


@pytest.mark.parametrize("value,enabled", [("true", True), (" FALSE ", False)])
def test_config_reads_summary_switch(monkeypatch, tmp_path, value, enabled):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_USE_SUMMARY", value)
    assert Config.from_env().use_summary is enabled


def test_config_rejects_invalid_summary_switch(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "test-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_USE_SUMMARY", "maybe")
    with pytest.raises(ValueError, match="AGENT_USE_SUMMARY"):
        Config.from_env()
    with pytest.raises(ValueError, match="use_summary"):
        Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key", use_summary=1)
