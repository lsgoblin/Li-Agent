"""UI 设置（主题/快捷键/展示）、应用与重载去重的离线测试。"""

import asyncio
import json

import pytest

from agent_core.state import AgentState
from coding_agent.host.config import Config
from coding_agent.host import ui_settings as uis
from coding_agent.host.session.store import SessionStore
from dataclasses import replace


def make_config(tmp_path, **overrides):
    return Config(
        api_key="unused",
        base_url="http://127.0.0.1:1",
        model="test",
        session_dir=str(tmp_path / "sessions"),
        workspace=str(tmp_path),
        **overrides,
    )


def write_settings(home, data):
    path = home / ".coding-agent/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def patch_home(monkeypatch, home):
    monkeypatch.setattr(uis.Path, "home", classmethod(lambda cls: home))


def test_defaults_without_settings(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.theme == uis.DEFAULT_THEME
    assert result.keybindings == ()
    assert result.display == uis.DEFAULT_DISPLAY
    assert result.diagnostics == ()
    assert result.load_failed is False


def test_theme_preset_object_with_override(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"theme": {"preset": "light", "codeTheme": "github-dark"}}})
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.theme.name == "light"
    assert result.theme.code_theme == "github-dark"
    assert result.diagnostics == ()


def test_theme_string_preset(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"theme": "mono"}})
    patch_home(monkeypatch, home)
    assert uis.resolve_ui_settings(make_config(tmp_path)).theme.name == "mono"


def test_invalid_theme_falls_back_with_diagnostic(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"theme": "does-not-exist"}})
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.theme == uis.DEFAULT_THEME
    assert any("未知主题" in line for line in result.diagnostics)


def test_keybindings_valid_ignored_and_malformed(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"keybindings": {
        "toggleTool": ["f2"], "bogusAction": ["x"], "scrollUp": 5}}})
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.overrides() == {"toggleTool": ("f2",)}
    assert any("未知快捷键动作" in line for line in result.diagnostics)
    assert any("scrollUp" in line for line in result.diagnostics)


def test_display_options_and_invalid(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"display": {"toolPreviewLines": 5, "showReasoning": False}}})
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.display.tool_preview_lines == 5
    assert result.display.show_reasoning is False

    write_settings(home, {"ui": {"display": {"toolPreviewLines": 0}}})
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.display.tool_preview_lines == uis.DEFAULT_DISPLAY.tool_preview_lines
    assert any("toolPreviewLines" in line for line in result.diagnostics)


def test_project_settings_require_trust(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    patch_home(monkeypatch, home)
    project = tmp_path / ".coding-agent/settings.json"
    project.parent.mkdir(parents=True, exist_ok=True)
    project.write_text(json.dumps({"ui": {"theme": "mono"}}), encoding="utf-8")

    untrusted = uis.resolve_ui_settings(make_config(tmp_path))
    assert untrusted.theme.name == "default"

    trusted = uis.resolve_ui_settings(make_config(tmp_path, trust_project_resources=True))
    assert trusted.theme.name == "mono"


def test_load_failed_on_invalid_json(tmp_path, monkeypatch):
    home = tmp_path / "home"
    path = home / ".coding-agent/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    patch_home(monkeypatch, home)
    result = uis.resolve_ui_settings(make_config(tmp_path))
    assert result.load_failed is True
    assert result.theme == uis.DEFAULT_THEME
    assert result.diagnostics

    # 修正设置文件后重载应恢复可用配置（可恢复）。
    write_settings(home, {"ui": {"theme": "mono"}})
    recovered = uis.resolve_ui_settings(make_config(tmp_path))
    assert recovered.load_failed is False
    assert recovered.theme.name == "mono"


def test_fingerprint_stable_and_changes(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_settings(home, {"ui": {"theme": "light"}})
    patch_home(monkeypatch, home)
    first = uis.resolve_ui_settings(make_config(tmp_path))
    second = uis.resolve_ui_settings(make_config(tmp_path))
    assert first.fingerprint() == second.fingerprint()

    write_settings(home, {"ui": {"theme": "mono"}})
    third = uis.resolve_ui_settings(make_config(tmp_path))
    assert third.fingerprint() != first.fingerprint()


def test_apply_ui_updates_transcript_and_is_safe_without_one():
    from coding_agent.plugins.entry.terminal import apply_ui
    from coding_agent.host.console.transcript import Transcript

    view = Transcript(interactive=True)
    holder = type("Prompt", (), {})()
    holder._transcript = view
    ui = uis.UiSettings(theme=uis.THEME_PRESETS["light"],
                        display=uis.DisplaySettings(tool_preview_lines=3))
    apply_ui(holder, ui)
    assert view.theme is ui.theme
    assert view.display.tool_preview_lines == 3

    # 测试替身/无展示快照的输入区不应抛错。
    apply_ui(object(), uis.DEFAULT_UI)


def test_keybindings_override_and_invalid_fallback():
    from coding_agent.plugins.entry.keys import build_keybindings
    from coding_agent.host.console.transcript import Transcript

    view = Transcript(interactive=True)

    def get_prompt():
        return None

    default, default_diag = build_keybindings(view, get_prompt)
    assert default_diag == []

    overridden, overridden_diag = build_keybindings(view, get_prompt, {"toggleTool": ["f2"]})
    assert overridden_diag == []
    assert len(overridden.bindings) == len(default.bindings)
    # toggleTool 是第一个绑定，覆盖后按键应改变。
    assert overridden.bindings[0].keys != default.bindings[0].keys

    broken, broken_diag = build_keybindings(
        view, get_prompt, {"toggleTool": ["definitely-not-a-key"]})
    assert broken_diag and "回退默认" in broken_diag[0]
    assert len(broken.bindings) == len(default.bindings)
    assert broken.bindings[0].keys == default.bindings[0].keys


def test_skill_reload_rescans_but_reports_no_change(tmp_path, monkeypatch):
    from coding_agent.plugins.entry import skill_view
    from coding_agent.host.skills import Skill, SkillCatalog

    calls = {"n": 0}

    def fake_discover(config):
        calls["n"] += 1
        skill = Skill(name="foo", description="d", file_path=tmp_path / "SKILL.md",
                      base_dir=tmp_path, source="project", disable_model_invocation=False,
                      fingerprint="abc")
        return SkillCatalog(skills=(skill,))

    monkeypatch.setattr(skill_view, "discover_skills", fake_discover)
    cache = skill_view.SkillCache(make_config(tmp_path))
    first = cache.reload(str(tmp_path))
    second = cache.reload(str(tmp_path))
    assert calls["n"] == 2
    assert cache.previous is first
    # 内容未变：diff 为空，调用方据此不重复注册。
    assert skill_view.catalog_diff(cache.previous, second) == ([], [], [])


def test_run_input_rejects_reload_mid_run():
    from coding_agent.plugins.entry.run_input import RunInput

    inputs = RunInput()
    inputs.accept("/reload")
    assert not inputs.steering
    assert not inputs.followups
    assert inputs.exit_requested is False
    inputs.accept("/steer 继续")
    assert list(inputs.steering) == ["继续"]


async def test_chat_reload_applies_then_reports_no_change(tmp_path, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as cli

    home = tmp_path / "home"
    home.mkdir()
    patch_home(monkeypatch, home)
    write_settings(home, {"ui": {"theme": "light"}})

    workspace = tmp_path / "ws"
    workspace.mkdir()
    skill = workspace / ".coding-agent/skills/foo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: foo\ndescription: d\n---\nbody\n", encoding="utf-8")

    config = Config(
        api_key="unused", base_url="http://127.0.0.1:1", model="test",
        session_dir=str(tmp_path / "sessions"), workspace=str(workspace),
        trust_project_resources=True,
    )

    class Script:
        def __init__(self):
            self.calls = 0

        async def prompt_async(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                # 启动后修改设置，下一次 /reload 应检测到变化并应用。
                write_settings(home, {"ui": {"theme": "mono"}})
                return "/reload"
            if self.calls == 2:
                return "/reload"
            return "/exit"

    monkeypatch.setattr(cli, "new_prompt", Script)
    await cli.chat(config)
    out = capsys.readouterr().out
    assert "已应用 UI 设置" in out
    assert "UI 设置无变化" in out
    assert "技能已重载" in out
    assert "技能无变化" in out


def test_resolve_ui_uses_given_workspace_scope(tmp_path, monkeypatch):
    """切换会话后按实际绑定工作区读取可信项目 ui，而不是启动工作区。"""
    home = tmp_path / "home"
    home.mkdir()
    patch_home(monkeypatch, home)
    startup = tmp_path / "startup"
    bound = tmp_path / "bound"
    for path, theme in ((startup, "mono"), (bound, "light")):
        path.mkdir()
        settings = path / ".coding-agent/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"ui": {"theme": theme}}), encoding="utf-8")

    config = Config(
        api_key="unused", base_url="http://127.0.0.1:1", model="test",
        session_dir=str(tmp_path / "sessions"), workspace=str(startup),
        trust_project_resources=True,
    )
    assert uis.resolve_ui_settings(config).theme.name == "mono"
    assert uis.resolve_ui_settings(config, str(bound)).theme.name == "light"
    # 未信任时项目 ui 不生效，绑定工作区也不会越权读取。
    untrusted = replace(config, trust_project_resources=False)
    assert uis.resolve_ui_settings(untrusted, str(bound)).theme.name == "default"


def test_keybinding_conflict_reverts_deterministically():
    """跨动作同键（含别名）必须告警并回退，不允许后者静默覆盖。"""
    from coding_agent.plugins.entry.keys import resolve_bindings
    from coding_agent.host.ui_settings import DEFAULT_KEYBINDINGS

    diagnostics = []
    resolved = resolve_bindings({"submit": ("c-o",)}, diagnostics)
    assert resolved["submit"] == DEFAULT_KEYBINDINGS["submit"]
    assert resolved["toggleTool"] == DEFAULT_KEYBINDINGS["toggleTool"]
    assert diagnostics and "冲突" in diagnostics[0]

    # 别名 tab 与 c-i 解析为同一键：覆盖 toggleTool=tab 会与 complete 默认冲突。
    alias_diagnostics = []
    aliased = resolve_bindings({"toggleTool": ("tab",)}, alias_diagnostics)
    assert aliased["toggleTool"] == DEFAULT_KEYBINDINGS["toggleTool"]
    assert aliased["complete"] == DEFAULT_KEYBINDINGS["complete"]
    assert alias_diagnostics and "冲突" in alias_diagnostics[0]

    # 两个覆盖互相抢同一键时都回退默认，结果仍无重复键。
    both = resolve_bindings({"toggleTool": ("f2",), "scrollUp": ("f2",)})
    parsed = [key for action in both for key in both[action]]
    assert len(parsed) == len(set(parsed))

    # 未冲突的自定义键保留。
    assert resolve_bindings({"toggleTool": ("f2",)})["toggleTool"] == ("f2",)


def _tool_block(prompt):
    prompt._transcript.tool({"tool_name": "bash", "tool_call_id": "1", "arguments": "{}"})
    return prompt._transcript.blocks[-1]


async def test_real_prompt_key_dispatch_default_and_after_override(monkeypatch):
    """真实 PromptSession + 输入管道：默认键、覆盖后新键与旧键的实际派发。"""
    monkeypatch.setenv("TERM", "xterm-256color")
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from coding_agent.plugins.entry.terminal import apply_ui, new_prompt

    async def submit(prompt, data):
        pipe.send_text(data)
        pipe.send_text("\r")
        return await asyncio.wait_for(prompt.prompt_async(), 5)

    # 默认：Ctrl+O 展开工具。
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        block = _tool_block(prompt)
        await submit(prompt, "\x0f")
        assert block["expanded"] is True

    # 默认：F2 无动作。
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        block = _tool_block(prompt)
        await submit(prompt, "\x1bOQ")
        assert block["expanded"] is False

    ui = uis.UiSettings(theme=uis.THEME_PRESETS["light"],
                        keybindings=(("toggleTool", ("f2",)),))
    # 生效后：F2 展开。
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        block = _tool_block(prompt)
        assert apply_ui(prompt, ui) == []
        await submit(prompt, "\x1bOQ")
        assert block["expanded"] is True

    # 生效后：原 Ctrl+O 不再展开。
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        block = _tool_block(prompt)
        apply_ui(prompt, ui)
        await submit(prompt, "\x0f")
        assert block["expanded"] is False


async def test_real_prompt_reload_is_idempotent_and_keeps_buffer():
    """连续重绑不叠加绑定，也不清掉输入草稿与历史。"""
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.output import DummyOutput

    from coding_agent.plugins.entry.terminal import apply_ui, new_prompt

    ui = uis.UiSettings(keybindings=(("toggleTool", ("f2",)),))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        history = prompt.history
        prompt.default_buffer.text = "draft-text"
        apply_ui(prompt, ui)
        first = sum(1 for b in prompt.app.key_bindings.bindings if b.keys == (Keys.F2,))
        apply_ui(prompt, ui)
        second = sum(1 for b in prompt.app.key_bindings.bindings if b.keys == (Keys.F2,))
        assert first == second == 1
        assert prompt.default_buffer.text == "draft-text"
        assert prompt.history is history


async def test_chat_startup_uses_session_bound_workspace(tmp_path, monkeypatch, capsys):
    """带会话启动时按会话绑定工作区解析 UI（项目切换后的实际范围）。"""
    from coding_agent.plugins.entry import terminal as cli

    home = tmp_path / "home"
    home.mkdir()
    patch_home(monkeypatch, home)
    startup = tmp_path / "startup"
    bound = tmp_path / "bound"
    startup.mkdir()
    bound.mkdir()
    bound_settings = bound / ".coding-agent/settings.json"
    bound_settings.parent.mkdir(parents=True)
    bound_settings.write_text(json.dumps({"ui": {"theme": "light"}}), encoding="utf-8")

    config = Config(
        api_key="unused", base_url="http://127.0.0.1:1", model="test",
        session_dir=str(tmp_path / "sessions"), workspace=str(startup),
        trust_project_resources=True,
    )
    store = SessionStore(config.session_dir)
    sid = store.new_session("task", workspace=bound)
    store.append_step(sid, AgentState(
        messages=[{"role": "user", "content": "task"}],
        finished=True, stop_reason="done", step=1, session_id=sid,
    ))

    recorded = []
    real = cli.resolve_ui_settings

    def spy(config, workspace=None):
        recorded.append(workspace)
        return real(config, workspace)

    monkeypatch.setattr(cli, "resolve_ui_settings", spy)

    class Script:
        async def prompt_async(self, *args, **kwargs):
            return "/exit"

    monkeypatch.setattr(cli, "new_prompt", Script)
    await cli.chat(config, session_id=sid)
    capsys.readouterr()
    assert recorded and recorded[0] == store.workspace(sid)
