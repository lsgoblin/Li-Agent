"""真实 API 集成测试的公共配置。"""

import os

import pytest

from coding_agent.config import Config, load_dotenv


@pytest.fixture
def api_config():
    load_dotenv()
    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        pytest.skip("未配置 DEEPSEEK_API_KEY，跳过真实 API 集成测试。")
    return Config.from_env()
