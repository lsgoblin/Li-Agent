"""真实 API 集成测试的公共配置。"""

import os

import pytest

from coding_agent.config import Config, load_dotenv


@pytest.fixture
def api_config(tmp_path, monkeypatch):
    load_dotenv()
    if not os.environ.get("AGENT_API_KEY", os.environ.get("DEEPSEEK_API_KEY", "")).strip():
        pytest.skip("未配置 AGENT_API_KEY / DEEPSEEK_API_KEY，跳过真实 API 集成测试。")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return Config.from_env()
