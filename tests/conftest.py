"""真实 API 集成测试的公共配置。"""

import os

import pytest

from coding_agent.host.config import Config, load_dotenv, project_root
from coding_agent.core.project_rules import RULE_NAMES


def check_live_root(base):
    """A synthetic test project must not inherit a checkout's instructions."""
    directory = base.resolve()
    boundary = project_root(directory)
    while True:
        if any((directory / name).is_file() for name in RULE_NAMES):
            raise ValueError("真实验收临时目录会继承上级项目规则，请在仓库外使用独立临时目录。")
        if directory == boundary:
            return
        directory = directory.parent


@pytest.fixture(autouse=True)
def isolated_live_root(request, tmp_path_factory):
    if request.node.name.startswith("test_live_") or "api_config" in request.fixturenames:
        check_live_root(tmp_path_factory.getbasetemp())



@pytest.fixture
def api_config(tmp_path, monkeypatch):
    load_dotenv()
    if not os.environ.get("AGENT_API_KEY", "").strip():
        pytest.skip("未配置 AGENT_API_KEY，跳过真实 API 集成测试。")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return Config.from_env()
