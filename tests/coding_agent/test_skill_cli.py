from pathlib import Path

from typer.testing import CliRunner

from agent_core.events import RunEvent
from agent_core.state import AgentState
from coding_agent.host import main as cli
from coding_agent.host.config import Config


def test_cli_skills_options_and_nonstream_diagnostics(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test")
    async def capture(task, config, *, on_event):
        assert config.skill_paths == ("技能 一", "技能 二")
        assert config.no_skills and config.trust_project_skills and not config.enable_skill_commands
        on_event(RunEvent("turn_start", "run", 1, "session", 1, {
            "skill_diagnostics": ("error: invalid SKILL.md",),
            "extension_diagnostics": ("error: invalid extension",),
        }))
        return AgentState(finished=True, stop_reason="done")
    monkeypatch.setattr(cli, "run_task", capture)
    result = CliRunner().invoke(cli.app, ["run", "task", "--no-stream", "--skill", "技能 一", "--skill", "技能 二",
        "--no-skills", "--trust-project-skills", "--no-skill-commands"])
    assert result.exit_code == 0, result.output
    assert result.output.count("invalid SKILL.md") == result.output.count("invalid extension") == 1
    assert result.output.index("[技能]") < result.output.index("[扩展]")


def test_trust_command_needs_no_api(monkeypatch, tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    result = CliRunner().invoke(cli.app, ["trust-skills", "--workspace", str(work), "--allow"])
    assert result.exit_code == 0, result.output
    assert (home / ".coding-agent/settings.json").is_file()


def test_skills_env_options(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key, value in {"AGENT_API_KEY": "unused", "AGENT_BASE_URL": "http://127.0.0.1:1", "AGENT_MODEL": "test",
        "AGENT_SKILL_PATHS": '["技能目录"]', "AGENT_NO_SKILLS": "true", "AGENT_ENABLE_SKILL_COMMANDS": "false"}.items():
        monkeypatch.setenv(key, value)
    config = Config.from_env()
    assert config.skill_paths == ("技能目录",) and config.no_skills and not config.enable_skill_commands
