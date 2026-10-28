"""配置只由编程助手应用读取。"""

import pytest

from agent_ai.deepseek import DEFAULT_BASE_URL, DEFAULT_MODEL
from coding_agent.config import Config


def test_config_defaults() -> None:
    config = Config(api_key="test-key")
    assert config.base_url == DEFAULT_BASE_URL
    assert config.model == DEFAULT_MODEL
    assert config.max_steps > 0
    assert config.no_progress_limit >= 2


def test_config_requires_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """没有 .env 也没有环境变量时必须报错。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError):
        Config.from_env()
