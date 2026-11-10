"""通用适配器参数边界及旧入口兼容，不构造成功模型响应。"""

import inspect

import pytest

from agent_ai.deepseek import stream_chat as legacy_stream
from agent_ai.openai_compatible import stream_chat
from coding_agent.config import Config
from coding_agent.core.export import redact


@pytest.fixture(autouse=True)
def isolated_model_environment(monkeypatch):
    # load_dotenv 会写入 os.environ；先登记清理，避免新增键泄漏到其他测试。
    for prefix in ("AGENT_", "DEEPSEEK_"):
        for name in ("API_KEY", "BASE_URL", "MODEL"):
            key = prefix + name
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


async def test_legacy_entry_returns_generic_generator_and_keeps_defaults():
    response = legacy_stream([], [], api_key="unused", max_tokens=0)
    assert response.ag_code is stream_chat.__code__
    assert inspect.signature(legacy_stream).parameters['model'].default == Config(api_key="unused").model
    try:
        with pytest.raises(ValueError, match="max_tokens"):
            await anext(response)
    finally:
        await response.aclose()


def test_generic_names_win_and_all_credential_sources_are_redacted(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("AGENT_API_KEY=generic-file-secret\nDEEPSEEK_API_KEY=legacy-file-secret\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_API_KEY", "generic-env-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "legacy-env-secret")
    monkeypatch.setenv("AGENT_BASE_URL", "https://compatible.example/v1")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://legacy.example/v1")
    monkeypatch.setenv("AGENT_MODEL", "generic-model")
    monkeypatch.setenv("DEEPSEEK_MODEL", "legacy-model")
    config = Config.from_env()
    assert config.api_key == "generic-env-secret"
    assert config.base_url == "https://compatible.example/v1" and config.model == "generic-model"
    secrets = Config.export_secrets_from_env()
    assert set(secrets) == {"generic-env-secret", "legacy-env-secret", "generic-file-secret", "legacy-file-secret"}
    assert all(value not in redact(" ".join(secrets), secrets) for value in secrets)
    assert config.api_key not in repr(config)


def test_generic_dotenv_and_legacy_config_both_work(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    names = ("API_KEY", "BASE_URL", "MODEL")
    for prefix in ("AGENT_", "DEEPSEEK_"):
        for name in names:
            monkeypatch.delenv(prefix + name, raising=False)
    (tmp_path / ".env").write_text("AGENT_API_KEY=file-key\nAGENT_BASE_URL=https://compatible.example/v1\nAGENT_MODEL=generic-model\n", encoding="utf-8")
    generic = Config.from_env()
    assert (generic.api_key, generic.model) == ("file-key", "generic-model")
    for name in names:
        monkeypatch.delenv("AGENT_" + name, raising=False)
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=old-key\nDEEPSEEK_BASE_URL=https://legacy.example/v1\nDEEPSEEK_MODEL=old-model\n", encoding="utf-8")
    old = Config.from_env()
    assert (old.api_key, old.base_url, old.model) == ("old-key", "https://legacy.example/v1", "old-model")


def test_explicit_empty_generic_key_does_not_fall_back(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", " ")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "legacy-key")
    with pytest.raises(RuntimeError, match="AGENT_API_KEY"):
        Config.from_env()
