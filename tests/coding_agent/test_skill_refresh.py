import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from coding_agent.host import builder as harness_builder

from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat_module
from coding_agent.plugins.entry.run_input import RunInput
from coding_agent.plugins.entry.skill_view import SkillCache, catalog_diff, format_skill_list
from coding_agent.plugins.skills import parser as skills_module
from coding_agent.host.session.store import SessionStore
from coding_agent.host.skills import SkillCatalog, discover_skills, expand_skill_input
from tests.coding_agent.test_skill_discovery import environment, write


def rewrite(path: Path, body: str) -> None:
    path.write_text(f"---\nname: {path.parent.name}\ndescription: useful\n---\n{body}", encoding="utf-8")


def test_fingerprint_tracks_content_not_skill_order(environment):
    home, work, config = environment
    write(work / ".coding-agent/skills", "a")
    write(work / ".coding-agent/skills", "b")
    first = discover_skills(config)
    second = discover_skills(config)
    assert first.fingerprint() == second.fingerprint()
    assert first.fingerprint() == SkillCatalog(tuple(reversed(first.skills)), first.diagnostics,
                                               first.grants, first.commands).fingerprint()
    rewrite(work / ".coding-agent/skills/a/SKILL.md", "changed body")
    assert discover_skills(config).fingerprint() != first.fingerprint()


def test_skill_list_shows_snapshot_fingerprint(environment):
    home, work, config = environment
    write(work / ".coding-agent/skills", "a")
    catalog = discover_skills(config)
    joined = "\n".join(format_skill_list(catalog, 80))
    assert f"快照指纹：{catalog.fingerprint()[:12]}" in joined


def test_refresh_reports_added_removed_and_changed(environment):
    home, work, config = environment
    root = work / ".coding-agent/skills"
    path = write(root, "a")
    write(root, "b")
    cache = SkillCache(config)
    cache.catalog_for(str(work))
    rewrite(path, "new body")
    shutil.rmtree(root / "b")
    write(root, "c")
    catalog = cache.refresh(str(work))
    added, removed, changed = catalog_diff(cache.previous, catalog)
    assert added == ["c"] and removed == ["b"] and changed == ["a"]
    assert [skill.name for skill in catalog.skills] == ["a", "c"]


async def test_chat_refresh_reports_diff_without_model(environment, monkeypatch, capsys):
    home, work, config = environment
    config = replace(config, session_dir=str(home.parent / "sessions"))
    root = work / ".coding-agent/skills"
    path = write(root, "a")

    def change_disk():
        rewrite(path, "new body")
        write(root, "later")

    class Script:
        calls = 0

        async def prompt_async(self, default=None):
            Script.calls += 1
            if Script.calls == 1:
                return "/skills"
            if Script.calls == 2:
                change_disk()
                return "/skills refresh"
            return "/exit"

    async def fail_stream(*args, **kwargs):
        raise AssertionError("查看与刷新技能不得请求模型")
        yield

    monkeypatch.setattr(app.requests, "stream_chat", fail_stream)
    monkeypatch.setattr(chat_module, "new_prompt", Script)
    await chat_module.chat(config)
    output = capsys.readouterr().out
    assert "与上次快照相比：新增 later；正文变化 a" in output
    assert "快照指纹：" in output
    assert SessionStore(config.session_dir).list_sessions() == []


def test_running_skills_command_is_rejected(capsys):
    queue = RunInput()
    queue.accept("/skills refresh")
    assert not queue.steering and not queue.followups
    assert "技能列表与刷新请在空闲时使用" in capsys.readouterr().out


def fake_run_factory(calls):
    async def fake_run(task, *, stream, tools, max_steps, max_retries, no_progress_limit,
                       prepare_messages, initial_state, on_checkpoint, before_tools, on_event, **kwargs):
        await prepare_messages([{"role": "user", "content": task}], tools.schemas())
        state = replace(initial_state, finished=True, stop_reason="done")
        await on_checkpoint(state)
        return state
    return fake_run


def count_discoveries(monkeypatch):
    calls = []
    original = harness_builder.discover_skills

    def counted(config):
        calls.append(str(Path(config.workspace).resolve()))
        return original(config)

    monkeypatch.setattr(harness_builder, "discover_skills", counted)
    return calls


async def test_scan_happens_once_per_entry(environment, monkeypatch):
    home, work, config = environment
    config = replace(config, session_dir=str(home.parent / "sessions"))
    write(work / ".coding-agent/skills", "a")
    calls = count_discoveries(monkeypatch)
    monkeypatch.setattr(app, "run", fake_run_factory(calls))
    store = SessionStore(config.session_dir)

    await app.run_task("first", config, store=store)
    assert len(calls) == 1
    [session_id] = store.list_sessions()

    calls.clear()
    await app.submit_turn(session_id, "second", config, store=store)
    assert len(calls) == 1

    calls.clear()
    await app.resume_task(session_id, config, store=store)
    assert len(calls) == 1 and calls[0] == str(work.resolve())


async def test_config_error_stops_turn_and_recovers_after_fix(environment, monkeypatch):
    home, work, config = environment
    config = replace(config, session_dir=str(home.parent / "sessions"))
    settings = work / ".coding-agent/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("{not json", encoding="utf-8")
    store = SessionStore(config.session_dir)
    session_id = store.new_session("first", workspace=work)
    state = store.load(session_id)
    state.messages.append({"role": "assistant", "content": "done"})
    state.finished, state.stop_reason = True, "done"
    store.append_step(session_id, state)
    before = (store.root / f"{session_id}.jsonl").read_bytes()
    monkeypatch.setattr(app, "run", fake_run_factory([]))

    with pytest.raises(ValueError, match="Skills 配置错误"):
        await app.submit_turn(session_id, "second", config, store=store)
    assert (store.root / f"{session_id}.jsonl").read_bytes() == before

    settings.write_text("{}\n", encoding="utf-8")
    state = await app.submit_turn(session_id, "second", config, store=store)
    assert state.finished and [m["content"] for m in state.messages if m["role"] == "user"] == ["first", "second"]


def test_read_failure_after_permission_change_is_reported(environment, monkeypatch):
    home, work, config = environment
    write(work / ".coding-agent/skills", "a")
    catalog = discover_skills(config)

    def denied(path):
        raise PermissionError("拒绝访问")

    monkeypatch.setattr(skills_module, "read_skill_text", denied)
    with pytest.raises(ValueError, match="技能展开失败"):
        expand_skill_input("/skill:a", catalog)


def test_cli_switches_override_project_settings(environment):
    home, work, config = environment
    write(work / ".coding-agent/skills", "a")
    settings = work / ".coding-agent/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{"enableSkillCommands": false}\n', encoding="utf-8")
    assert discover_skills(config).commands is False
    assert discover_skills(replace(config, enable_skill_commands=True)).commands is True
    settings.write_text('{"enableSkillCommands": true}\n', encoding="utf-8")
    assert discover_skills(replace(config, enable_skill_commands=False)).commands is False


def test_trust_switch_applies_to_project_skills(environment):
    home, work, config = environment
    write(work / ".coding-agent/skills", "a")
    assert [skill.name for skill in discover_skills(config).skills] == ["a"]
    untrusted = discover_skills(replace(config, trust_project_skills=False))
    assert not untrusted.skills
    assert any("未获信任" in diagnostic.message for diagnostic in untrusted.diagnostics)
