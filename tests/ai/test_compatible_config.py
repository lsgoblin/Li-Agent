"""通用适配器参数边界及显式连接配置，不构造成功模型响应。"""

import pytest

from agent_ai.openai_compatible import stream_chat
from coding_agent.host.config import Config
from coding_agent.host.session.export import redact


@pytest.fixture(autouse=True)
def isolated_model_environment(monkeypatch):
    # load_dotenv 会写入 os.environ；先登记清理，避免新增键泄漏到其他测试。
    for key in ("AGENT_API_KEY", "AGENT_BASE_URL", "AGENT_MODEL"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)


@pytest.mark.parametrize("field", ["api_key", "base_url", "model"])
@pytest.mark.parametrize("value", ["", " ", None])
async def test_adapter_rejects_empty_connection_setting(field, value):
    options = dict(api_key="unused", base_url="http://127.0.0.1:1", model="any-model")
    options[field] = value
    response = stream_chat([], [], **options)
    try:
        with pytest.raises(ValueError, match=field):
            await anext(response)
    finally:
        await response.aclose()


def test_environment_overrides_dotenv_and_secrets_are_redacted(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("AGENT_API_KEY=file-secret\nAGENT_BASE_URL=https://file.example/v1\nAGENT_MODEL=file-model\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_API_KEY", "env-secret")
    monkeypatch.setenv("AGENT_BASE_URL", "https://compatible.example/v1")
    monkeypatch.setenv("AGENT_MODEL", "generic-model")
    config = Config.from_env()
    assert (config.api_key, config.base_url, config.model) == ("env-secret", "https://compatible.example/v1", "generic-model")
    secrets = Config.export_secrets_from_env()
    assert set(secrets) == {"env-secret", "file-secret"}
    assert all(value not in redact(" ".join(secrets), secrets) for value in secrets)
    assert config.api_key not in repr(config)


def test_generic_dotenv_supplies_all_required_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("AGENT_API_KEY=file-key\nAGENT_BASE_URL=https://compatible.example/v1\nAGENT_MODEL=generic-model\n", encoding="utf-8")
    config = Config.from_env()
    assert (config.api_key, config.base_url, config.model) == ("file-key", "https://compatible.example/v1", "generic-model")


@pytest.mark.parametrize("name", ["AGENT_API_KEY", "AGENT_BASE_URL", "AGENT_MODEL"])
@pytest.mark.parametrize("value", [None, " "])
def test_missing_connection_setting_is_reported(monkeypatch, tmp_path, name, value):
    monkeypatch.chdir(tmp_path)
    for key, setting in {"AGENT_API_KEY":"unused", "AGENT_BASE_URL":"https://compatible.example/v1", "AGENT_MODEL":"generic-model"}.items():
        monkeypatch.setenv(key, setting)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        Config.from_env()


def test_removed_legacy_names_do_not_supply_connection(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name, value in {"DEEPSEEK_API_KEY":"old-key", "DEEPSEEK_BASE_URL":"https://legacy.example/v1", "DEEPSEEK_MODEL":"old-model"}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="AGENT_API_KEY, AGENT_BASE_URL, AGENT_MODEL"):
        Config.from_env()
