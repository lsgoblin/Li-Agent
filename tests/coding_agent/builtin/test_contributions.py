"""验证内置插件只解析命令，操作、授权和持久化由宿主决定。"""

from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.builtin import commands
from coding_agent.builtin.contributions import contribute
from coding_agent.builtin.registry import CommandAction, PLUGIN_COMMANDS
from coding_agent.cli import chat
from coding_agent.core.builtin_commands import COMMAND_NAMES, visible_commands
from coding_agent.harness.preset import apply_preset, session_binding
from coding_agent.harness.tool_registry import build_default_registry
from coding_agent.prompts.builder import build_preview
from tests.coding_agent.harness.test_presets import host


@pytest.mark.parametrize("key,fact", [
    ("/review", None), ("/plan", False), ("/todo", True), ("/usage", None),
])
def test_handler_sees_only_arguments_and_one_fact(host, monkeypatch, key, fact):
    owner, description = PLUGIN_COMMANDS[key]
    config = replace(host, enabled_plugins=(owner,))
    calls = []

    def parse(args, value):
        calls.append((args, value))
        return None, "parsed", None

    def register(ctx):
        ctx.commands.register(key[1:], description, parse)

    monkeypatch.setattr(type(commands.PACKAGES[owner]), "load", lambda self: register)
    assert commands.dispatch(key, ["x"], config, object(), "session") == (config, "parsed", None)
    assert calls == [(("x",), fact)]

    disabled = replace(config, disabled_plugins=(owner,))
    assert key not in visible_commands(disabled) and key[1:] in COMMAND_NAMES
    with pytest.raises(ValueError, match="未启用"):
        commands.dispatch(key, [], disabled, object(), "session")
    assert len(calls) == 1


def test_wrong_owner_cannot_change_state(host, monkeypatch):
    def register(ctx):
        ctx.commands.register("usage", "usage", lambda *_: (CommandAction.PLAN_ON, "", None))

    monkeypatch.setattr(type(commands.PACKAGES["builtin.usage_monitor"]), "load", lambda self: register)
    with pytest.raises(ValueError, match="无权"):
        commands.dispatch("/usage", [], host, object(), "session")
    assert not host.plan_mode

    with pytest.raises(ValueError, match="未声明"):
        contribute(host, "commands", {"builtin.filesystem": register}, pytest.fail)


def test_disabled_prompt_keeps_read_only_policy(host):
    coding = apply_preset(host)
    review, _, draft = commands.dispatch("/review", ["src"], coding, None, None)
    assert "Review src." in draft
    assert session_binding(review) == session_binding(apply_preset(replace(host, preset="review")))
    disabled = replace(review, disabled_plugins=("builtin.review",))
    with pytest.raises(ValueError, match="已变化"):
        apply_preset(disabled, session_binding(review))

    plan = replace(coding.with_session_plan(True), disabled_plugins=("builtin.plan",))
    for config in (disabled, plan):
        preview = build_preview(Path(host.workspace), ("read",), None, 4000, config=config)
        assert not {"builtin.review", "builtin.plan"}.intersection(s.source for s in preview.sections)
        assert "Review the code" not in preview.text and "Plan only." not in preview.text
        assert "Read only." in preview.text


def test_tool_guidance_matches_permitted_callbacks(host):
    config = replace(host, allowed_tools=("read", "grep", "bash"), disabled_plugins=("builtin.shell",))
    registry = build_default_registry(config.workspace, config=config, discovery_tools=True)
    assert list(registry.records) == registry.names() == ["read", "grep"]
    assert [schema["function"]["name"] for schema in registry.schemas()] == registry.names()
    for name in ("bash", "write", "find"):
        with pytest.raises(KeyError):
            registry.get(name)


async def test_toggle_review_rechecks_command_before_creating_draft(host, monkeypatch, capsys):
    drafts = []

    class Prompt:
        messages = iter(["/plugins disable builtin.review", "/help", "/review private",
                         "/plugins enable builtin.review", "/review src", "/exit"])

        async def prompt_async(self, **kwargs):
            if "default" in kwargs:
                drafts.append(kwargs["default"])
            return next(self.messages)

    monkeypatch.setattr(chat, "new_prompt", Prompt)
    monkeypatch.setattr(chat, "run_task", lambda *_a, **_kw: pytest.fail("草稿未经用户提交"))
    await chat.chat(host)
    output = capsys.readouterr()
    assert "builtin.review 未启用" in output.out + output.err
    assert PLUGIN_COMMANDS["/review"][1] not in output.out
    assert drafts == ["Review src. Return a prioritized code review report."]
