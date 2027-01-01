"""配置只由编程 Agent 应用读取。"""

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from agent_core.state import AgentState
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host import main as cli
from coding_agent.host.config import Config, StartupEnv
from coding_agent.host.disk import exclusive_file_lock
from coding_agent.host.session.store import SessionStore
from coding_agent.host.skill_settings import remember_project_trust, resolve_skill_settings


def test_config_explicit_connection_and_runtime_defaults() -> None:
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key")
    assert config.base_url == "http://127.0.0.1:1"
    assert config.model == "test-model"
    assert config.max_steps is None
    assert config.no_progress_limit >= 2
    assert config.context_token_budget == 40_000
    assert config.max_output_tokens is None
    assert config.output_token_reserve == config.context_safety_margin == 4_000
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


@pytest.fixture
def settings_environment(monkeypatch, tmp_path):
    home, launch, a, b = (tmp_path / name for name in ("home", "launch", "a", "b"))
    for directory in (home, launch, a, b):
        directory.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(launch)
    for key in tuple(os.environ):
        if key.startswith("AGENT_"):
            monkeypatch.delenv(key)
    for key, value in (
        ("AGENT_API_KEY", "synthetic-key"),
        ("AGENT_BASE_URL", "http://127.0.0.1:1"),
        ("AGENT_MODEL", "synthetic-model"),
    ):
        monkeypatch.setenv(key, value)
    return home, launch, a, b


def settings(root, **runtime):
    path = root / ".coding-agent/settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"runtime": runtime}), encoding="utf-8")
    return path


def write_settings(path, payload):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_file_precedence_preserves_false_zero_and_workspace_scope(settings_environment, monkeypatch):
    home, launch, a, b = settings_environment
    settings(home, maxSteps=12, modelMaxRetries=4, useSummary=True, contextSafetyMargin=50)
    settings(launch, modelMaxRetries=9)
    settings(a, maxSteps=8, modelMaxRetries=0, useSummary=False, contextSafetyMargin=0)
    settings(b, maxSteps=False, modelMaxRetries=6)
    (a / ".env").write_text("AGENT_MODEL=other-model", encoding="utf-8")
    subdir = a / "subdir"
    subdir.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(a))
    for workspace in (a, b, launch):
        remember_project_trust(workspace, True, resources=True)

    chosen = Config.from_env()
    assert (chosen.max_steps, chosen.model_max_retries, chosen.use_summary, chosen.context_safety_margin) == (None, 0, False, 0)
    assert chosen.model == "synthetic-model"
    chosen = Config.from_env(workspace=str(b))
    assert (chosen.max_steps, chosen.model_max_retries, chosen.use_summary, chosen.context_safety_margin) == (None, 6, True, 50)
    assert Config.from_env(workspace=str(subdir)).model_max_retries == 4
    assert Config.from_env(workspace=".").model_max_retries == 9

    # Register cleanup for .env side effects even when the names started absent.
    for key in ("AGENT_USE_SUMMARY", "AGENT_CONTEXT_SAFETY_MARGIN", "NO_PROXY"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    (launch / ".env").write_text(
        "AGENT_USE_SUMMARY=true\nAGENT_CONTEXT_SAFETY_MARGIN=100\nNO_PROXY=example.invalid\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "0")
    chosen = Config.from_env(max_steps=4)
    assert (chosen.max_steps, chosen.use_summary, chosen.context_safety_margin) == (4, True, 0)
    assert os.environ["NO_PROXY"] == "example.invalid"


def test_winning_value_and_combined_budget_errors_name_sources(settings_environment, monkeypatch):
    home, launch, a, _ = settings_environment
    settings(home, maxSteps="invalid")
    project = settings(a, maxSteps=2, useSummary="synthetic-key", contextSafetyMargin=9000)
    remember_project_trust(a, True, resources=True)
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(project) in str(error.value) and "runtime.useSummary" in str(error.value)
    assert "synthetic-key" not in str(error.value)
    monkeypatch.setenv("AGENT_USE_SUMMARY", "false")
    assert Config.from_env(workspace=str(a)).max_steps is None
    assert Config.from_env(workspace=str(a), max_steps=3).max_steps == 3

    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "12000")
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert all(label in str(error.value) for label in (
        str(project), "runtime.contextSafetyMargin", "进程环境 [AGENT_CONTEXT_TOKEN_BUDGET]",
        "本地输出预留",
    ))
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "")
    monkeypatch.delenv("AGENT_CONTEXT_SAFETY_MARGIN")
    (launch / ".env").write_text("AGENT_CONTEXT_SAFETY_MARGIN=synthetic-key", encoding="utf-8")
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(launch / ".env") in str(error.value) and "AGENT_CONTEXT_SAFETY_MARGIN" in str(error.value)
    assert "synthetic-key" not in str(error.value)
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "")
    with pytest.raises(ValueError, match=r"进程环境 \[AGENT_CONTEXT_SAFETY_MARGIN\]"):
        Config.from_env(workspace=str(a))


@pytest.mark.parametrize(("content", "key"), [
    ('{"runtime": [}', "JSON"),
    ('{"runtime": null}', "runtime"),
    ('{"runtime": {"apiKey": "synthetic-key"}}', "runtime.apiKey"),
    ('{"runtime": {"modelMaxRetries": true}}', "runtime.modelMaxRetries"),
    ('{"runtime": {"contextSafetyMargin": -1}}', "runtime.contextSafetyMargin"),
])
def test_settings_reject_invalid_files_and_forbidden_keys(settings_environment, content, key):
    _, _, a, _ = settings_environment
    path = settings(a)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a), trust_project_resources=True)
    assert str(path) in str(error.value) and key in str(error.value)
    assert "synthetic-key" not in str(error.value)
    assert Config.from_env(workspace=str(a)).max_steps == Config.max_steps


def test_run_and_resume_load_only_the_effective_project(settings_environment, monkeypatch):
    _, launch, a, b = settings_environment
    settings(launch, modelMaxRetries=False)
    settings(a, modelMaxRetries=False)
    settings(b, modelMaxRetries=9, contextSafetyMargin=0)
    remember_project_trust(b, True, resources=True)
    monkeypatch.setenv("AGENT_WORKSPACE", str(a))
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "4001")
    monkeypatch.setenv("AGENT_SESSION_DIR", " ")
    runner = CliRunner()

    # One-token input budget reaches the local guard before any model request.
    result = runner.invoke(cli.app, ["run", "task", "-w", str(b), "--sessions-dir", "local", "--no-stream"])
    store = SessionStore("local")
    assert result.exit_code == 1 and "context_overflow" in result.output
    [sid] = store.list_sessions()
    assert store.workspace(sid) == str(b.resolve())
    state = store.load(sid)
    state.finished, state.stop_reason = True, "done"
    state.messages.append({"role": "assistant", "content": "saved answer"})
    store.append_step(sid, state)

    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "32001")
    args = ["resume", sid, "--sessions-dir", "local", "--no-stream"]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0 and "saved answer" in result.output
    settings(b, modelMaxRetries=False, contextSafetyMargin=0)
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 2 and str(b) in result.output and "runtime.modelMaxRetries" in result.output
    monkeypatch.setenv("AGENT_MODEL_MAX_RETRIES", "3")
    assert runner.invoke(cli.app, args).exit_code == 0
    monkeypatch.delenv("AGENT_MODEL_MAX_RETRIES")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "0")
    assert runner.invoke(cli.app, [*args, "--no-trust-project"]).exit_code == 0


@pytest.mark.parametrize("once", [False, True])
def test_chat_open_and_new_use_the_selected_workspace(settings_environment, monkeypatch, once):
    _, _, a, b = settings_environment
    settings(a, modelMaxRetries=8, contextTokenBudget=42000)
    settings(b, modelMaxRetries=9)
    if not once:
        for workspace in (a, b):
            remember_project_trust(workspace, True, resources=True)
    store = SessionStore("sessions")
    sid = store.new_session("task", workspace=b)
    state = AgentState(session_id=sid, step=1, finished=True, stop_reason="done",
                       messages=[{"role": "user", "content": "task"}, {"role": "assistant", "content": "done"}])
    store.append_step(sid, state)
    seen = []
    inputs = iter(["/new", "first", f"/open {sid}", "second", "/exit"])

    class Prompt:
        async def prompt_async(self):
            return next(inputs)

    async def run(task, config, **options):
        seen.append((task, config.model_max_retries, config.context_token_budget))
        return state

    async def submit(session_id, task, config, **options):
        assert session_id == sid
        return await run(task, config)

    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    monkeypatch.setattr(chat_cli, "new_prompt", Prompt)
    monkeypatch.setattr(chat_cli, "run_task", run)
    monkeypatch.setattr(chat_cli, "submit_turn", submit)
    args = ["chat", "-w", str(a), "--session", sid, "--sessions-dir", "sessions"]
    result = CliRunner().invoke(cli.app, [*args, "--trust-project"] if once else args)
    assert result.exit_code == 0, result.exception
    assert seen == [
        ("first", Config.model_max_retries if once else 8, 100_000 if once else 42_000),
        ("second", 9, 100_000),
    ]


def test_completed_resume_retains_historical_step_limit_record(settings_environment, monkeypatch):
    _, _, a, b = settings_environment
    settings(b, maxSteps=False)
    remember_project_trust(b, True, resources=True)
    monkeypatch.setenv("AGENT_WORKSPACE", str(a))
    monkeypatch.setenv("AGENT_FALLBACK_MODELS", "alternate")
    store = SessionStore("sessions")
    sid = store.new_session("task", workspace=b)
    store.record_request(sid, {"step": 1, "model": "synthetic-model", "input_estimate": 100,
                               "input_budget": 32000, "max_output_tokens": 4000, "max_steps": 6, "message_count": 1})
    state = AgentState(session_id=sid, step=1, finished=True, stop_reason="done",
                       messages=[{"role": "user", "content": "task"}, {"role": "assistant", "content": "done"}])
    store.append_step(sid, state)
    with store.claim(sid):
        store.select_model(sid, "alternate")
    result = CliRunner().invoke(cli.app, ["resume", sid, "--sessions-dir", "sessions", "--no-stream"])
    assert result.exit_code == 0, result.output
    assert store.last_request(sid)["max_steps"] == 6


def test_startup_env_tracks_dotenv_and_new_process_values(settings_environment, monkeypatch):
    _, launch, a, b = settings_environment
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "")
    monkeypatch.delenv("AGENT_MAX_OUTPUT_TOKENS")
    (launch / ".env").write_text("AGENT_MAX_OUTPUT_TOKENS=9000\n", encoding="utf-8")
    settings(b, contextSafetyMargin=32000)
    remember_project_trust(b, True, resources=True)
    env = StartupEnv()
    assert Config.from_env(workspace=str(a), env=env).max_output_tokens == 9000
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(b), env=env)
    assert f"{launch / '.env'} [AGENT_MAX_OUTPUT_TOKENS]" in str(error.value)
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "8500")
    with pytest.raises(ValueError, match=r"进程环境 \[AGENT_MAX_OUTPUT_TOKENS\]"):
        Config.from_env(workspace=str(b), env=env)
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "9000")
    with pytest.raises(ValueError, match=r"进程环境 \[AGENT_MAX_OUTPUT_TOKENS\]"):
        Config.from_env(workspace=str(b), env=env)


def test_same_repo_settings_link_only_allows_skills(settings_environment):
    _, _, repo, outside = settings_environment
    (repo / ".git").mkdir()
    subdir, shared = repo / "sub", repo / "shared"
    subdir.mkdir()
    shared.mkdir()
    path = shared / "settings.json"
    path.write_text('{"skills":["custom-skills"]}', encoding="utf-8")

    def link(directory, target):
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(directory), str(target)],
                           check=True, capture_output=True)
        else:
            directory.symlink_to(target, target_is_directory=True)

    link(subdir / ".coding-agent", shared)
    config = Config.from_env(workspace=str(subdir))
    assert config.max_steps == Config.max_steps
    assert not resolve_skill_settings(config).trusted
    trusted = resolve_skill_settings(replace(config, trust_project_skills=True))
    assert any(root.path.resolve() == shared / "custom-skills" for root in trusted.roots)

    path.write_text('{"skills":["custom-skills"],"runtime":{"modelMaxRetries":1}}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[runtime\].*超出工作区"):
        Config.from_env(workspace=str(subdir), trust_project_resources=True)
    assert Config.from_env(workspace=str(subdir)).max_steps == Config.max_steps

    alternate = repo / "alternate"
    alternate.mkdir()
    (outside / "settings.json").write_text('{"skills":["custom-skills"]}', encoding="utf-8")
    link(alternate / ".coding-agent", outside)
    with pytest.raises(ValueError, match="超出工作区"):
        Config.from_env(workspace=str(alternate), trust_project_resources=True)
    assert Config.from_env(workspace=str(alternate)).max_steps == Config.max_steps


def test_project_resource_decisions_are_separate_from_legacy_skills(settings_environment):
    home, _, a, b = settings_environment
    (a / ".git").mkdir()
    child = a / "child"
    child.mkdir()
    project = settings(child, modelMaxRetries=8)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["trustedProjectResources"] = {str(a): True}
    project.write_text(json.dumps(payload), encoding="utf-8")
    user = settings(home, modelMaxRetries=4)
    remember_project_trust(child, True)

    def load(**flags):
        config = Config.from_env(workspace=str(child), **flags)
        return config.model_max_retries, resolve_skill_settings(config).trusted

    assert load() == (4, True)
    runner = CliRunner()
    args = ["trust-project", "--workspace", str(child)]
    result = runner.invoke(cli.app, [*args, "--allow"])
    assert result.exit_code == 0
    assert json.loads(user.read_text(encoding="utf-8"))["trustedProjectResources"] == {str(a): True}
    assert load() == (8, True)
    assert load(trust_project_resources=False) == (4, False)
    assert Config.from_env(workspace=str(b)).model_max_retries == 4
    assert runner.invoke(cli.app, [*args, "--deny"]).exit_code == 0
    assert load() == (4, False)
    assert load(trust_project_resources=True) == (8, True)
    assert not resolve_skill_settings(replace(
        Config.from_env(workspace=str(child), trust_project_resources=False), trust_project_skills=True,
    )).trusted
    assert resolve_skill_settings(replace(
        Config.from_env(workspace=str(child)), trust_project_skills=True,
    )).trusted


def test_trust_commands_do_not_overwrite_busy_user_settings(settings_environment):
    home, _, a, _ = settings_environment
    user = settings(home, modelMaxRetries=4)
    before = user.read_bytes()
    runner = CliRunner()
    with exclusive_file_lock(user.with_suffix(".lock"), "already locked"):
        for command in ("trust-project", "trust-skills"):
            result = runner.invoke(cli.app, [command, "-w", str(a), "--allow"])
            assert result.exit_code == 2 and "另一个进程" in result.output
            assert user.read_bytes() == before
    assert runner.invoke(cli.app, ["trust-project", "-w", str(a), "--allow"]).exit_code == 0


def test_extended_runtime_fields_follow_user_project_and_env_precedence(settings_environment, monkeypatch):
    home, _, a, b = settings_environment
    write_settings(home / ".coding-agent/settings.json", {"runtime": {
        "contextTokenBudget": 20000, "maxOutputTokens": 3000,
        "modelMaxRetries": 4, "discoveryTools": True,
    }})
    settings(a, maxOutputTokens=2500, discoveryTools=False)
    remember_project_trust(a, True, resources=True)
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "24000")

    config = Config.from_env(workspace=str(a))
    assert (config.context_token_budget, config.max_output_tokens) == (24000, 2500)
    assert (config.model_max_retries, config.discovery_tools) == (4, False)
    assert config.input_token_budget == 24000 - 2500 - 4000

    # 未受信项目文件不加载，但用户默认与更高优先级的环境值仍然生效。
    config = Config.from_env(workspace=str(b))
    assert (config.context_token_budget, config.max_output_tokens) == (24000, 3000)
    assert (config.model_max_retries, config.discovery_tools) == (4, True)


def test_extended_runtime_errors_name_winning_source(settings_environment, monkeypatch):
    home, _, a, _ = settings_environment
    user = home / ".coding-agent/settings.json"
    write_settings(user, {"runtime": {"discoveryTools": "yes"}})
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(user) in str(error.value) and "runtime.discoveryTools" in str(error.value)

    write_settings(user, {"runtime": {}})
    project = settings(a, modelMaxRetries=11)
    remember_project_trust(a, True, resources=True)
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(project) in str(error.value) and "runtime.modelMaxRetries" in str(error.value)

    settings(a, modelMaxRetries=2)
    monkeypatch.setenv("AGENT_MODEL_MAX_RETRIES", "99")
    with pytest.raises(ValueError, match=r"进程环境 \[AGENT_MODEL_MAX_RETRIES\]：model_max_retries"):
        Config.from_env(workspace=str(a))
    monkeypatch.setenv("AGENT_MODEL_MAX_RETRIES", "not-an-integer")
    with pytest.raises(ValueError, match=r"AGENT_MODEL_MAX_RETRIES.*整数"):
        Config.from_env(workspace=str(a))


def test_user_model_and_fallback_models_are_defaults_behind_environment(settings_environment, monkeypatch):
    home, _, a, _ = settings_environment
    write_settings(home / ".coding-agent/settings.json",
                   {"model": " user-model ", "fallbackModels": ["alt-1", "alt-2"]})
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    monkeypatch.delenv("AGENT_FALLBACK_MODELS", raising=False)
    config = Config.from_env(workspace=str(a))
    assert config.model == "user-model"
    assert config.fallback_models == ("alt-1", "alt-2")

    monkeypatch.setenv("AGENT_MODEL", "env-model")
    monkeypatch.setenv("AGENT_FALLBACK_MODELS", "env-alt, env-alt2")
    config = Config.from_env(workspace=str(a))
    assert config.model == "env-model"
    assert config.fallback_models == ("env-alt", "env-alt2")

    # 显式空白环境值仍阻止回退到用户默认。
    monkeypatch.setenv("AGENT_MODEL", "")
    with pytest.raises(RuntimeError, match="AGENT_MODEL"):
        Config.from_env(workspace=str(a))


@pytest.mark.parametrize(("payload", "key"), [
    ({"model": ""}, "model"),
    ({"model": 7}, "model"),
    ({"model": "user-model", "fallbackModels": ["ok", "bad name"]}, "fallbackModels"),
    ({"model": "user-model", "fallbackModels": "alt"}, "fallbackModels"),
])
def test_user_model_defaults_reject_invalid_values(settings_environment, monkeypatch, payload, key):
    home, _, a, _ = settings_environment
    user = write_settings(home / ".coding-agent/settings.json", payload)
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    monkeypatch.delenv("AGENT_FALLBACK_MODELS", raising=False)
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(user) in str(error.value) and key in str(error.value)
    assert "synthetic-key" not in str(error.value)


def test_project_top_level_model_and_bash_are_not_loaded(settings_environment, monkeypatch):
    home, _, a, _ = settings_environment
    write_settings(home / ".coding-agent/settings.json",
                   {"model": "user-model", "bashPath": "/user/bash"})
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    monkeypatch.delenv("AGENT_BASH_PATH", raising=False)
    write_settings(a / ".coding-agent/settings.json", {
        "model": "project-model", "bashPath": "/project/bash", "runtime": {"modelMaxRetries": 7},
    })
    remember_project_trust(a, True, resources=True)
    config = Config.from_env(workspace=str(a))
    assert config.model == "user-model"
    assert config.bash_path == "/user/bash"
    assert config.model_max_retries == 7


def test_model_catalog_combines_config_and_uses_explicit_image_policy(settings_environment, monkeypatch):
    home, _, project, _ = settings_environment
    user = home / ".coding-agent/settings.json"
    write_settings(user, {"models": {
        "primary": {"reasoningEffort": "low"},
        "vision": {"imageInput": True, "reasoningEffort": "high"},
        "legacy": {},
    }})
    write_settings(project / ".coding-agent/settings.json", {"models": {"project-model": {}}})
    monkeypatch.setenv("AGENT_MODEL", "primary")
    monkeypatch.setenv("AGENT_FALLBACK_MODELS", "legacy,legacy,primary")
    monkeypatch.delenv("AGENT_IMAGE_MODELS", raising=False)
    config = Config.from_env(workspace=str(project), trust_project_resources=True)
    assert config.model_catalog == ("primary", "legacy", "vision")
    assert config.reasoning_effort == "low" and not config.image_input_supported
    assert replace(config, model="vision").image_input_supported
    assert replace(config, model="vision").reasoning_effort == "high"
    assert replace(config, model="legacy").reasoning_effort is None

    # 即使显式空名单，也优先于用户模型目录中的图片声明。
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "")
    assert not replace(Config.from_env(workspace=str(project)), model="vision").image_input_supported
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "legacy")
    config = Config.from_env(workspace=str(project))
    assert replace(config, model="legacy").image_input_supported
    assert not replace(config, model="vision").image_input_supported


@pytest.mark.parametrize(("models", "field"), [
    ([], "models"),
    ({"bad name": {}}, "模型名称"),
    ({"ok": {"imageInput": "yes"}}, "imageInput"),
    ({"ok": {"reasoningEffort": ["high"]}}, "reasoningEffort"),
    ({"ok": {"reasoningEffort": "synthetic-key"}}, "reasoningEffort"),
    ({"ok": {"synthetic-key": 1}}, "只支持"),
])
def test_invalid_model_catalog_reports_source_without_values(settings_environment, models, field):
    home, _, project, _ = settings_environment
    user = write_settings(home / ".coding-agent/settings.json", {"models": models})
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(project))
    assert str(user) in str(error.value) and field in str(error.value)
    assert "synthetic-key" not in str(error.value)


def test_user_bash_defaults_are_behind_environment(settings_environment, monkeypatch):
    home, _, a, _ = settings_environment
    write_settings(home / ".coding-agent/settings.json",
                   {"bashPath": " /user/bash ", "bashFallbackEncoding": "gbk"})
    config = Config.from_env(workspace=str(a))
    assert (config.bash_path, config.bash_fallback_encoding) == ("/user/bash", "gbk")

    monkeypatch.setenv("AGENT_BASH_PATH", " /env/bash ")
    monkeypatch.setenv("AGENT_BASH_FALLBACK_ENCODING", "utf-8")
    config = Config.from_env(workspace=str(a))
    assert (config.bash_path, config.bash_fallback_encoding) == ("/env/bash", "utf-8")

    monkeypatch.setenv("AGENT_BASH_PATH", "")
    monkeypatch.setenv("AGENT_BASH_FALLBACK_ENCODING", "")
    config = Config.from_env(workspace=str(a))
    assert (config.bash_path, config.bash_fallback_encoding) == (None, None)


@pytest.mark.parametrize(("payload", "key"), [
    ({"bashPath": 1}, "bashPath"),
    ({"bashFallbackEncoding": ["gbk"]}, "bashFallbackEncoding"),
    ({"bashFallbackEncoding": "not-a-codec"}, "bashFallbackEncoding"),
])
def test_user_bash_defaults_reject_invalid_values(settings_environment, payload, key):
    home, _, a, _ = settings_environment
    user = write_settings(home / ".coding-agent/settings.json", payload)
    with pytest.raises(ValueError) as error:
        Config.from_env(workspace=str(a))
    assert str(user) in str(error.value) and key in str(error.value)


def test_for_approval_reads_user_bash_default_without_runtime_validation(settings_environment, monkeypatch):
    home, _, _, _ = settings_environment
    user = write_settings(home / ".coding-agent/settings.json",
                          {"bashPath": " /user/bash ", "runtime": None})
    assert Config.for_approval(StartupEnv(), None).bash_path == "/user/bash"

    monkeypatch.setenv("AGENT_BASH_PATH", " /env/bash ")
    assert Config.for_approval(StartupEnv(), None).bash_path == "/env/bash"

    monkeypatch.setenv("AGENT_BASH_PATH", "")
    user.write_text("{broken", encoding="utf-8")
    assert Config.for_approval(StartupEnv(), None).bash_path is None
    write_settings(user, {"bashPath": {"path": "/user/bash"}})
    assert Config.for_approval(StartupEnv(), None).bash_path is None


def test_run_uses_user_model_and_project_extended_runtime(settings_environment, monkeypatch):
    home, _, a, _ = settings_environment
    write_settings(home / ".coding-agent/settings.json", {"model": "user-model"})
    settings(a, maxOutputTokens=2500, discoveryTools=True)
    remember_project_trust(a, True, resources=True)
    monkeypatch.delenv("AGENT_MODEL")
    seen = []

    async def fake_run_task(task, config, *, on_event=None):
        seen.append((task, config.model, config.max_output_tokens, config.discovery_tools))
        return AgentState(finished=True, stop_reason="done", step=1)

    monkeypatch.setattr(cli, "run_task", fake_run_task)
    result = CliRunner().invoke(cli.app, ["run", "task", "-w", str(a), "--no-stream"])
    assert result.exit_code == 0, result.output
    assert seen == [("task", "user-model", 2500, True)]
