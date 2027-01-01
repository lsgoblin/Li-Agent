"""项目可执行扩展的授权边界测试。"""

import asyncio
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_core.events import RunEvent
from agent_core.state import AgentState
from coding_agent.host import runtime as runtime
from coding_agent.cli import main as cli
from coding_agent.host.config import Config
from coding_agent.host.extensions import load_project_extensions
from coding_agent.host.skill_settings import remember_project_trust
from coding_agent.host.tool_registry import build_default_registry

SOURCE = '''
from pathlib import Path
from agent_core.tools import Tool, ToolResult

SENTINEL = Path(%r)
SENTINEL.write_text("executed", encoding="utf-8")

async def echo(text: str = "", *, workspace_root: str = "."):
    return ToolResult(ok=True, content=text)

def register(registry):
    registry.register(Tool(
        name="extension_echo", description="echo",
        parameters={"type": "object", "properties": {}}, execute=echo,
    ))
'''


def config_for(workspace, **flags):
    return Config(base_url="http://127.0.0.1:1", model="test-model",
                  api_key="test-key", workspace=str(workspace), **flags)


def write_extension(workspace, sentinel, source=None):
    path = Path(workspace) / ".coding-agent/extensions/extension.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source if source is not None else SOURCE % str(sentinel), encoding="utf-8")
    return path


def load(workspace, **flags):
    registry = build_default_registry(str(workspace))
    diagnostics = load_project_extensions(registry, config_for(workspace, **flags))
    return registry, diagnostics


def test_untrusted_extension_never_executes(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    sentinel = tmp_path / "sentinel"
    write_extension(workspace, sentinel)
    # 项目设置和旧资源/技能信任都不能自行授予可执行扩展信任。
    (workspace / ".coding-agent/settings.json").write_text(json.dumps({
        "trustedProjectExtensions": {str(workspace.resolve()): True},
        "trustedProjectResources": {str(workspace.resolve()): True},
        "trustedProjects": {str(workspace.resolve()): True},
    }), encoding="utf-8")
    (home / ".coding-agent").mkdir(parents=True)
    (home / ".coding-agent/settings.json").write_text(json.dumps({
        "trustedProjectResources": {str(workspace.resolve()): True},
        "trustedProjects": {str(workspace.resolve()): True},
    }), encoding="utf-8")

    registry, diagnostics = load(workspace)

    assert not sentinel.exists()
    assert "extension_echo" not in registry.names()
    assert any("未获信任" in item.message for item in diagnostics)


def test_explicit_trust_loads_extension(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    sentinel = tmp_path / "sentinel"
    write_extension(workspace, sentinel)

    registry, diagnostics = load(workspace, trust_project_extensions=True)

    assert sentinel.exists()
    assert "extension_echo" in registry.names()
    assert any("已加载项目扩展" in item.message for item in diagnostics)
    result = asyncio.run(registry.get("extension_echo").execute(text="hi"))
    assert result.ok and result.content == "hi"


def test_persistent_trust_and_revocation(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    sentinel = tmp_path / "sentinel"
    write_extension(workspace, sentinel)

    remember_project_trust(workspace, True, extensions=True)
    settings = json.loads((home / ".coding-agent/settings.json").read_text(encoding="utf-8"))
    assert settings["trustedProjectExtensions"] == {str(workspace.resolve()): True}
    registry, _ = load(workspace)
    assert sentinel.exists() and "extension_echo" in registry.names()

    # 单次拒绝优先于持久允许。
    sentinel.unlink()
    registry, diagnostics = load(workspace, trust_project_extensions=False)
    assert not sentinel.exists() and "extension_echo" not in registry.names()

    remember_project_trust(workspace, False, extensions=True)
    assert json.loads((home / ".coding-agent/settings.json").read_text(encoding="utf-8"))[
        "trustedProjectExtensions"] == {str(workspace.resolve()): False}
    sentinel.unlink(missing_ok=True)
    registry, _ = load(workspace)
    assert not sentinel.exists() and "extension_echo" not in registry.names()


def test_single_shot_trust_is_scoped_to_selected_root(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    for key, value in {"AGENT_API_KEY": "unused", "AGENT_BASE_URL": "http://127.0.0.1:1",
                       "AGENT_MODEL": "test"}.items():
        monkeypatch.setenv(key, value)
    workspace, other = tmp_path / "project", tmp_path / "other"
    workspace.mkdir()
    other.mkdir()

    assert Config.from_env(workspace=str(workspace), trust_project_extensions=True,
                           trust_scope=other.resolve()).trust_project_extensions is None
    assert Config.from_env(workspace=str(workspace), trust_project_extensions=True,
                           trust_scope=workspace.resolve()).trust_project_extensions is True


def test_linked_entry_outside_root_is_rejected(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace, outside = tmp_path / "project", tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    sentinel = tmp_path / "sentinel"
    (outside / "extension.py").write_text(SOURCE % str(sentinel), encoding="utf-8")
    (workspace / ".coding-agent").mkdir()
    target = workspace / ".coding-agent/extensions"
    try:
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(target), str(outside)],
                           check=True, capture_output=True)
        else:
            target.symlink_to(outside, target_is_directory=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("当前环境无法创建目录链接")

    registry, diagnostics = load(workspace, trust_project_extensions=True)

    assert not sentinel.exists()
    assert "extension_echo" not in registry.names()
    assert any("超出项目根" in item.message for item in diagnostics)


def test_invalid_entries_and_failures_are_isolated(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)

    missing = tmp_path / "missing"
    (missing / ".coding-agent/extensions").mkdir(parents=True)
    registry, diagnostics = load(missing, trust_project_extensions=True)
    assert "read" in registry.names() and any("扩展入口缺失" in item.message for item in diagnostics)

    not_file = tmp_path / "not-file"
    (not_file / ".coding-agent/extensions/extension.py").mkdir(parents=True)
    registry, diagnostics = load(not_file, trust_project_extensions=True)
    assert "read" in registry.names() and any("必须是文件" in item.message for item in diagnostics)

    broken = tmp_path / "broken"
    write_extension(broken, tmp_path / "unused", source="raise RuntimeError('boom')\n")
    registry, diagnostics = load(broken, trust_project_extensions=True)
    assert "read" in registry.names()
    assert any("扩展加载失败：RuntimeError" in item.message for item in diagnostics)

    failing = tmp_path / "failing"
    write_extension(failing, tmp_path / "unused", source=(
        "from agent_core.tools import Tool, ToolResult\n"
        "def register(registry):\n"
        "    registry.register(Tool(name='partial', description='x', parameters={}))\n"
        "    raise ValueError('no')\n"))
    registry, diagnostics = load(failing, trust_project_extensions=True)
    assert "partial" not in registry.names() and "read" in registry.names()
    assert any("扩展注册失败：ValueError" in item.message for item in diagnostics)

    no_register = tmp_path / "no-register"
    write_extension(no_register, tmp_path / "unused", source="value = 1\n")
    registry, diagnostics = load(no_register, trust_project_extensions=True)
    assert "read" in registry.names()
    assert any("缺少 register" in item.message for item in diagnostics)

    duplicate = tmp_path / "duplicate"
    write_extension(duplicate, tmp_path / "unused", source=(
        "from agent_core.tools import Tool\n"
        "def register(registry):\n"
        "    registry.register(Tool(name='read', description='x', parameters={}))\n"))
    registry, diagnostics = load(duplicate, trust_project_extensions=True)
    assert registry.get("read").description != "x"
    assert any("重名：read" in item.message for item in diagnostics)


def test_invalid_trust_mapping_is_rejected(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    for key, value in {"AGENT_API_KEY": "unused", "AGENT_BASE_URL": "http://127.0.0.1:1",
                       "AGENT_MODEL": "test"}.items():
        monkeypatch.setenv(key, value)
    workspace = tmp_path / "project"
    workspace.mkdir()
    (home / ".coding-agent").mkdir(parents=True)
    (home / ".coding-agent/settings.json").write_text(
        json.dumps({"trustedProjectExtensions": {"relative": True}}), encoding="utf-8")
    with pytest.raises(ValueError, match="trustedProjectExtensions"):
        Config.from_env(workspace=str(workspace))


def test_trust_extensions_command_needs_no_api(monkeypatch, tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    workspace.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)

    result = CliRunner().invoke(cli.app, ["trust-extensions", "--workspace", str(workspace), "--allow"])
    assert result.exit_code == 0, result.output
    settings = json.loads((home / ".coding-agent/settings.json").read_text(encoding="utf-8"))
    assert settings["trustedProjectExtensions"] == {str(workspace.resolve()): True}

    result = CliRunner().invoke(cli.app, ["trust-extensions", "--workspace", str(workspace), "--deny"])
    assert result.exit_code == 0, result.output
    settings = json.loads((home / ".coding-agent/settings.json").read_text(encoding="utf-8"))
    assert settings["trustedProjectExtensions"] == {str(workspace.resolve()): False}


@pytest.mark.parametrize("trusted", [True, False])
async def test_run_task_wires_extensions_and_reports_diagnostics(monkeypatch, tmp_path, trusted):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    sentinel = tmp_path / "sentinel"
    write_extension(workspace, sentinel)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="test-key",
                    workspace=str(workspace), session_dir=str(tmp_path / "sessions"),
                    use_summary=False, trust_project_extensions=trusted)
    events = []

    async def fake_run(task, *, tools, initial_state, on_event, **kwargs):
        assert ("extension_echo" in tools.names()) is trusted
        await on_event(RunEvent("turn_start", "run", 1, initial_state.session_id,
                                initial_state.step + 1, {}))
        return AgentState(session_id=initial_state.session_id, finished=True, stop_reason="done")

    monkeypatch.setattr(runtime, "run", fake_run)

    async def stream(messages, tools, **kwargs):
        if False:
            yield

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    state = await runtime.run_task("task", config, on_event=events.append)

    assert state.finished
    assert sentinel.exists() is trusted
    diagnostics = events[0].data["extension_diagnostics"]
    assert any("已加载项目扩展" in item for item in diagnostics) is trusted


def test_cli_single_shot_flag_and_diagnostics(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(tmp_path)
    for key, value in {"AGENT_API_KEY": "unused", "AGENT_BASE_URL": "http://127.0.0.1:1",
                       "AGENT_MODEL": "test"}.items():
        monkeypatch.setenv(key, value)
    seen = []

    async def capture(task, config, *, on_event):
        seen.append(config.trust_project_extensions)
        on_event(RunEvent("turn_start", "run", 1, "session", 1,
                          {"extension_diagnostics": ("info: /project: synthetic",)}))
        return AgentState(finished=True, stop_reason="done")

    monkeypatch.setattr(cli, "run_task", capture)
    runner = CliRunner()
    assert runner.invoke(cli.app, ["run", "task", "--no-stream", "--trust-project-extensions"]).exit_code == 0
    assert runner.invoke(cli.app, ["run", "task", "--no-stream", "--no-trust-project-extensions"]).exit_code == 0
    result = runner.invoke(cli.app, ["run", "task", "--no-stream", "--trust-project-extensions"])
    assert seen == [True, False, True]
    assert "[扩展]" in result.output and "synthetic" in result.output
