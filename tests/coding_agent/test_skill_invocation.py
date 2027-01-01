from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host.runtime import run_task, resume_task, submit_turn
from coding_agent.host.skills import discover_skills, expand_skill_input, format_skills, SkillCatalog
from coding_agent.host.prompt import build_system_prompt
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.entry.run_input import RunInput
from tests.coding_agent.test_skill_discovery import environment, write


def test_catalog_contains_metadata_only_and_escapes_xml(environment):
    home, work, config = environment
    path = write(home / "extra")
    path.write_text("---\nname: 'a<&'\ndescription: 'use <x> & y'\n---\nSECRET-BODY", encoding="utf-8")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path),)))
    prompt, _ = build_system_prompt(work, ["read"], None, 32000, catalog)
    assert "a&lt;&amp;" in prompt and "use &lt;x&gt; &amp; y" in prompt
    assert "SECRET-BODY" not in prompt and "400" in prompt
    assert format_skills(SkillCatalog()) == ""
    path.write_text("---\ndescription: hidden\ndisable-model-invocation: true\n---\nSECRET-BODY", encoding="utf-8")
    hidden = discover_skills(replace(config, no_skills=True, skill_paths=(str(path),)))
    assert not format_skills(hidden)
    expanded = expand_skill_input("/skill:sample 参数 <&", hidden)
    assert "SECRET-BODY" in expanded and "用户参数：参数 <&" in expanded
    assert "description:" not in expanded and "sha256=" in expanded and "source=" in expanded
    assert "<original_input>/skill:sample 参数 &lt;&amp;</original_input>" in expanded
    with pytest.raises(ValueError, match="关闭"):
        expand_skill_input("/skill:sample", replace(hidden, commands=False))
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="变化"):
        expand_skill_input("/skill:sample", hidden)


async def test_invalid_and_oversized_do_not_create_session(environment):
    home, work, config = environment
    store = SessionStore(work / "sessions")
    with pytest.raises(ValueError, match="未知"):
        await run_task("/skill:missing 参数", config, store=store)
    assert not store.list_sessions()
    path = write(home / "extra")
    path.write_text("---\ndescription: useful\n---\n" + "x" * 5000, encoding="utf-8")
    config = replace(config, no_skills=True, skill_paths=(str(path),), context_token_budget=9000)
    with pytest.raises(ValueError, match="预算"):
        await run_task("/skill:sample", config, store=store)
    assert not store.list_sessions()


async def test_saved_expansion_is_not_rebuilt_on_resume(environment):
    home, work, config = environment
    path = write(home / "extra")
    catalog = discover_skills(replace(config, no_skills=True, skill_paths=(str(path),)))
    expanded = expand_skill_input("/skill:sample original args", catalog)
    store = SessionStore(work / "sessions")
    sid = store.new_session(expanded, workspace=work)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    path.write_text("new disk body", encoding="utf-8")
    # 固定消息超预算：只验证恢复数据边界，不请求/构造模型响应。
    state = await resume_task(sid, replace(config, context_token_budget=8001, no_skills=True), store=store)
    assert state.stop_reason == "context_overflow" and state.messages[0]["content"] == expanded
    assert "new disk body" not in state.messages[0]["content"]
    prior = (store.root / f"{sid}.jsonl").read_bytes()
    with pytest.raises(ValueError, match="未知"):
        await submit_turn(sid, "/skill:missing", replace(config, no_skills=True), store=store)
    assert (store.root / f"{sid}.jsonl").read_bytes() == prior and prior.startswith(before)


async def test_followup_budget_rejection_keeps_complete_history(environment):
    home, work, config = environment
    path = write(home / "extra")
    store = SessionStore(work / "sessions")
    sid = store.new_session("initial " + "x" * 5000, workspace=work)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "done"})
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)
    config = replace(config, no_skills=True, skill_paths=(str(path),), context_token_budget=14000)
    before = (store.root / f"{sid}.jsonl").read_bytes()
    with pytest.raises(ValueError, match="预算"):
        await submit_turn(sid, "/skill:sample " + "z" * 2000, config, store=store)
    assert (store.root / f"{sid}.jsonl").read_bytes() == before


def test_running_skill_input_queues_raw_once():
    queue = RunInput()
    queue.accept("/skill:sample args")
    queue.accept("/follow /skill:sample later")
    assert list(queue.steering) == ["/skill:sample args"]
    assert list(queue.followups) == ["/skill:sample later"]
