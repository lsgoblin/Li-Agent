import json
from dataclasses import replace
from pathlib import Path

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.console.render import render_history
from coding_agent.host.session.store import SessionStore
from coding_agent.host.session.input_history import display_meta, display_text, parse_skill_message
from coding_agent.host.skills import discover_skills, expand_skill_input
from tests.coding_agent.test_skill_discovery import environment, write

BODY = "BODY-SECRET-XYZ 正文"


def prepare(environment, name="receipt"):
    home, work, config = environment
    path = write(work / ".coding-agent/skills", name)
    path.write_text(f"---\nname: {name}\ndescription: useful\n---\n{BODY}", encoding="utf-8")
    config = replace(config, session_dir=str(home.parent / "sessions"))
    catalog = discover_skills(config)
    raw = f"/skill:{name} 归档 <&"
    expanded = expand_skill_input(raw, catalog)
    store = SessionStore(config.session_dir)
    session_id = store.new_session(expanded, workspace=work)
    state = store.load(session_id)
    state.messages.append({"role": "assistant", "content": "done"})
    state.finished, state.stop_reason = True, "done"
    store.append_step(session_id, state)
    return work, config, store, session_id, raw, expanded


def test_parse_round_trip_keeps_original_input(environment):
    work, config, store, session_id, raw, expanded = prepare(environment)
    expansion = parse_skill_message(expanded)
    assert expansion is not None
    assert expansion.original_input == raw
    assert expansion.arguments == "归档 <&"
    assert expansion.body.strip() == BODY
    assert expansion.sha256 in expanded and expansion.source == "project"
    assert display_text(expanded) == raw
    assert "sha256=" in display_meta(expansion)
    assert parse_skill_message("普通消息") is None and display_text("普通消息") == "普通消息"


def test_history_nodes_and_turns_use_original_input(environment):
    work, config, store, session_id, raw, expanded = prepare(environment)
    points = store.user_history(session_id)
    assert points[0]["text"] == expanded and points[0]["display"] == raw
    nodes = store.message_nodes(session_id)
    assert nodes[0]["text"] == raw and nodes[0]["mode"] == "edit"
    assert store.history(session_id)[0]["task"] == raw
    write(work / ".coding-agent/skills", "receipt").write_text(
        "---\nname: receipt\ndescription: useful\n---\n新的磁盘正文", encoding="utf-8")
    assert store.load(session_id).messages[0]["content"] == expanded
    assert "新的磁盘正文" not in expanded


def test_fork_draft_starts_from_original_input(environment):
    work, config, store, session_id, raw, expanded = prepare(environment)
    child = store.fork(session_id, message=1)
    assert store.draft_prompt(child) == raw
    state = store.submit_draft(child, raw)
    assert state.messages[-1]["content"] == raw


def test_html_export_hides_body_but_jsonl_keeps_it(environment):
    work, config, store, session_id, raw, expanded = prepare(environment)
    html_path = store.export(session_id, work.parent / "session.html")
    jsonl_path = store.export(session_id, work.parent / "session.jsonl")
    html = Path(html_path).read_text(encoding="utf-8")
    assert BODY not in html
    assert "sha256=" in html and "skill:receipt" in html
    assert BODY in Path(jsonl_path).read_text(encoding="utf-8")
    payload = json.loads(Path(jsonl_path).read_text(encoding="utf-8").splitlines()[0])
    assert payload["task"] == expanded


async def test_queued_skill_failure_keeps_history(environment):
    work, config, store, session_id, raw, expanded = prepare(environment)
    before = (store.root / f"{session_id}.jsonl").read_bytes()
    with pytest.raises(ValueError, match="未知或未获授权"):
        await app.submit_turn(session_id, "/skill:missing", config, store=store, steering=True)
    assert (store.root / f"{session_id}.jsonl").read_bytes() == before


def test_render_history_prefers_display(capsys):
    render_history([{"message": 1, "text": "展开后的完整正文", "display": "/skill:receipt 参数"}], messages=True)
    output = capsys.readouterr().out
    assert "skill:receipt" in output and "展开后的完整正文" not in output
