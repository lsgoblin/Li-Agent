"""Prompt discovery, expansion and the existing chat submission boundary."""

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit.document import Document
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host import main as cli
from coding_agent.host.config import Config
from coding_agent.host.templates import discover_prompt_templates, expand_prompt_input
from coding_agent.host.session.store import SessionStore


@pytest.fixture
def environment(tmp_path, monkeypatch):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    home.mkdir()
    workspace.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("AGENT_API_KEY", "template-synthetic-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "template-model")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    config = Config.from_env(workspace=str(workspace))
    return home, workspace, config


def template(scope, name, body):
    path = scope / ".coding-agent/prompts" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path.resolve()


def test_scope_and_duplicate_diagnostics(environment):
    home, workspace, config = environment
    user = template(home, "same", "user")
    project = template(workspace, "same", "project")
    template(workspace, "hidden", "denied by default")
    (workspace / ".coding-agent/settings.json").write_text(
        json.dumps({"trustedProjectResources": {str(workspace): True}}), encoding="utf-8")
    assert discover_prompt_templates(config) == ({"same": user}, [])
    assert discover_prompt_templates(replace(config, trust_project_skills=True)) == ({"same": user}, [])

    allowed = replace(config, trust_project_resources=True)
    found, diagnostics = discover_prompt_templates(allowed)
    assert found["same"] == project and "hidden" in found
    assert len(diagnostics) == 1 and "同名" in diagnostics[0] and str(user) in diagnostics[0]
    (home / ".coding-agent/settings.json").write_text(
        json.dumps({"trustedProjectResources": {str(workspace): True}}), encoding="utf-8")
    assert expand_prompt_input("/prompt:same", config) == "project"
    assert expand_prompt_input("/prompt:same", replace(config, trust_project_resources=False)) == "user"


def directory_link(link, target):
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_unlinked_user_templates_remain_available_when_home_is_git_root(environment):
    home, _, config = environment
    (home / ".git").mkdir()
    nested = home / "project"
    nested.mkdir()
    resource = template(home, "review", "user")
    assert discover_prompt_templates(replace(config, workspace=str(nested))) == ({"review": resource}, [])


def test_user_directory_link_respects_project_trust(environment):
    home, _, config = environment
    nested = home / "project"
    (nested / ".git").mkdir(parents=True)
    resource = template(nested, "project-only", "from project")
    link = home / ".coding-agent/prompts"
    link.parent.mkdir()
    directory_link(link, resource.parent)

    config = replace(config, workspace=str(nested))
    found, diagnostics = discover_prompt_templates(config)
    assert not found and len(diagnostics) == 1 and "未信任项目内" in diagnostics[0]
    assert discover_prompt_templates(replace(config, trust_project_resources=True)) == (
        {"project-only": resource}, [])


def test_trusted_project_does_not_scan_a_link_outside_workspace(environment, tmp_path):
    _, workspace, config = environment
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hidden.md").write_text("outside", encoding="utf-8")
    link = workspace / ".coding-agent/prompts"
    link.parent.mkdir()
    directory_link(link, outside)
    assert discover_prompt_templates(config) == ({}, [])
    found, diagnostics = discover_prompt_templates(replace(config, trust_project_resources=True))
    assert not found and len(diagnostics) == 1 and "越界" in diagnostics[0]


def test_argument_syntax_and_failure(environment):
    home, _, config = environment
    template(home, "review", "---\ndescription: test\n---\n$1 | ${2:-fallback} | ${@:2:1} | $ARGUMENTS")
    assert expand_prompt_input(r'/prompt:review "two words" D:\dir\file "$1"', config) == (
        r"two words | D:\dir\file | D:\dir\file | two words D:\dir\file $1")
    assert expand_prompt_input('/prompt:review one ""', config) == "one | fallback |  | one"
    with pytest.raises(ValueError, match="缺少第 1 个参数"):
        expand_prompt_input("/prompt:review", config)
    with pytest.raises(ValueError, match="引号未闭合"):
        expand_prompt_input('/prompt:review "one', config)
    with pytest.raises(ValueError, match="未知提示模板"):
        expand_prompt_input("/prompt:absent", config)


def test_chat_template_diagnostics_draft_queue_and_one_saved_message(environment, monkeypatch):
    home, workspace, config = environment
    template(home, "review", "user $1")
    template(workspace, "review", "project $1")
    supplied = iter(["/prompts", "/prompt:review", '/prompt:review "first item"', "/exit"])
    drafts = []
    sent = []

    class Prompt:
        async def prompt_async(self, default=""):
            drafts.append(default)
            return next(supplied)

    async def stream(messages, *args, **kwargs):
        sent.append(messages[-1]["content"])
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    original_run = chat_cli.RunInput.run

    async def run_with_followup(inputs, turn, prompt):
        if not sent and not inputs.followups and drafts[-1] == "/prompt:review":
            inputs.accept('/follow /prompt:review "queued item"')
        return await original_run(inputs, turn, prompt)

    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    monkeypatch.setattr(chat_cli, "new_prompt", Prompt)
    monkeypatch.setattr(chat_cli.RunInput, "run", run_with_followup)
    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    result = CliRunner().invoke(cli.app, ["chat", "--trust-project"])
    assert result.exit_code == 0, result.exception
    assert "同名 /prompt:review" in result.output and "缺少第 1 个参数" in result.output
    assert "/prompt:review" in drafts
    store = SessionStore(config.session_dir)
    [session_id] = store.list_sessions()
    assert [m["content"] for m in store.load(session_id).messages if m["role"] == "user"] == [
        "project first item", "project queued item"]
    assert sent == ["project first item", "project queued item"]


def test_prompt_completion_and_running_queue_keep_original_invocation():
    completer = chat_cli.CommandCompleter()
    completer.templates = lambda: ["review", "review-tests", "other"]
    found = list(completer.get_completions(Document("/prompt:REV"), None))
    assert [value.text for value in found] == ["review", "review-tests"]
    queue = chat_cli.RunInput()
    queue.accept('/prompt:review "quoted value"')
    assert list(queue.steering) == ['/prompt:review "quoted value"']


async def test_invalid_queued_template_stays_unconsumed(environment, monkeypatch):
    home, _, config = environment
    template(home, "review", "review $1")
    calls = []

    async def stream(messages, *args, **kwargs):
        calls.append(messages[-1]["content"])
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    store = SessionStore(config.session_dir)
    initial = await runtime.run_task("plain task", config, store=store)
    inputs = chat_cli.RunInput()
    inputs.accept("/follow /prompt:review")
    with pytest.raises(ValueError, match="缺少第 1 个参数"):
        await runtime.submit_turn(initial.session_id, inputs.followups[0], config, store=store,
                                  on_user_saved=inputs.followups.popleft)
    assert list(inputs.followups) == ["/prompt:review"]
    assert calls == ["plain task"] and store.load(initial.session_id) == initial


async def test_template_budget_failure_precedes_session_creation(environment):
    home, _, config = environment
    template(home, "review", "review $1")
    config = replace(config, context_token_budget=8001)
    store = SessionStore(config.session_dir)
    with pytest.raises(ValueError, match="提示模板展开超过输入预算"):
        await runtime.run_task("/prompt:review one", config, store=store)
    assert not store.list_sessions()
