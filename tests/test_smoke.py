"""冒烟测试：只测已经写好的部分。

核心模块还是 NotImplementedError，所以这里不测 loop / tools 的执行逻辑。
等第一个垂直切片跑通，再加上真正的行为测试。
"""

from __future__ import annotations

import json

import pytest

from agent.config import DEFAULT_BASE_URL, DEFAULT_MODEL, Config
from agent.llm import Usage
from agent.loop import AgentState
from agent.tools import build_default_registry


def test_config_defaults() -> None:
    config = Config(api_key="test-key")
    assert config.base_url == DEFAULT_BASE_URL
    assert config.model == DEFAULT_MODEL
    assert config.max_steps > 0
    assert config.no_progress_limit >= 2


def test_config_requires_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """没有 .env 也没有环境变量时必须报错，而不是带着空 key 去请求。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError):
        Config.from_env()


def test_registry_has_core_tools() -> None:
    registry = build_default_registry()
    assert set(registry.names()) == {"read", "edit", "bash"}


def test_tool_schemas_are_json_serializable() -> None:
    registry = build_default_registry()
    payload = json.dumps(registry.schemas())
    assert '"read"' in payload and '"edit"' in payload and '"bash"' in payload


def test_record_action_detects_no_progress() -> None:
    state = AgentState()
    assert state.record_action("read:src/a.py", limit=3) is False
    assert state.record_action("read:src/a.py", limit=3) is False
    assert state.record_action("read:src/a.py", limit=3) is True


def test_record_action_allows_varied_work() -> None:
    state = AgentState()
    for sig in ("read:a", "edit:a", "bash:pytest"):
        assert state.record_action(sig, limit=3) is False


def test_usage_defaults_to_zero() -> None:
    usage = Usage()
    assert usage.prompt_tokens == 0
    assert usage.completion_tokens == 0
