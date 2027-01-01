"""Existing-branch switches through chat with isolated sessions and model streams."""

import asyncio
import json
import signal
from dataclasses import replace

import pytest

from agent_ai.types import StreamEvent, Usage
from coding_agent.host import runtime as app
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from test_extension_runtime import SOURCE, write_extension
from test_message_fork import history


@pytest.fixture
def branches(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    config = Config(api_key="mock-key", base_url="http://127.0.0.1:1", model="mock-model",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"), use_summary=False)
    return config, SessionStore(config.session_dir)


def followup(store, sid, text, answer):
    state = store.load(sid).next_turn(text)
    store.append_step(sid, state)
    state.messages.append({"role": "assistant", "content": answer})
    state.step += 1
    state.finished, state.stop_reason = True, "done"
    store.append_step(sid, state)


def scripted_prompt(monkeypatch, commands):
    commands = iter(commands)

    class Input:
        async def prompt_async(self, default=""):
            command = next(commands)
            return command() if callable(command) else command

    monkeypatch.setattr(cli, "new_prompt", Input)


async def test_switch_both_ways_uses_only_active_history_and_needed_summary(branches, monkeypatch, tmp_path):
    config, store = branches
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1)
    followup(store, b, "B-only question", "B-only answer")
    a_before, b_before = store.load(a), store.load(b)
    a_log = store.root / f"{a}.jsonl"
    b_log = store.root / f"{b}.jsonl"
    a_bytes, b_bytes = a_log.read_bytes(), b_log.read_bytes()
    requested, main = [], []

    async def stream(messages, tools, **options):
        if not tools:
            suffix = json.loads(messages[-1]["content"])
            requested.append(suffix)
            answer = "SUMMARY FROM A" if len(requested) == 1 else "SUMMARY FROM B"
            if len(requested) == 1:
                assert a_log.read_bytes() == a_bytes
        else:
            main.append(messages)
            answer = "new reply"
        yield StreamEvent("text_delta", text=answer)
        yield StreamEvent("usage", usage=Usage(7, 2))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    scripted_prompt(monkeypatch, [f"/open {b} --summary", "continue B", f"/open {a} --summary",
                                  "continue A", f"/open {b}", "/exit"])
    await cli.chat(config, session_id=a)

    assert requested == [a_before.messages[5:], [*b_before.messages[5:],
                         {"role": "user", "content": "continue B"},
                         {"role": "assistant", "content": "new reply"}]]
    b_request, a_request = (json.dumps(request, ensure_ascii=False) for request in main)
    assert "SUMMARY FROM A" in b_request and "B-only answer" in b_request
    assert "源分支的未来答案" not in b_request and "SUMMARY FROM B" not in b_request
    assert "SUMMARY FROM B" in a_request and "源分支的未来答案" in a_request
    assert "B-only answer" not in a_request and "SUMMARY FROM A" not in a_request
    assert store.load(a).messages[:len(a_before.messages)] == a_before.messages
    assert store.load(b).messages[:len(b_before.messages)] == b_before.messages
    assert a_log.read_bytes().startswith(a_bytes) and b_log.read_bytes().startswith(b_bytes)
    assert store.last_request(a)["step"] == a_before.step + 1
    assert store.last_request(b)["step"] == b_before.step + 1
    reopened = SessionStore(store.root)
    imported = store.import_session(store.export(b, tmp_path / "switch.jsonl"))
    assert store.branch_info(imported)["summaries"] == reopened.branch_info(b)["summaries"]
    assert reopened.branch_info(b)["summaries"][0]["source"]["session_id"] == a


@pytest.mark.parametrize("target", ["id", "last"])
async def test_switch_summary_budget_uses_retained_extension(branches, monkeypatch, tmp_path, capsys, target):
    config, store = branches
    config = replace(config, trust_project_extensions=True)
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1)
    followup(store, b, "target question", "target answer")
    assert store.summaries(tmp_path)[0]["session_id"] == b
    log = tmp_path / "extension.log"
    entry = write_extension(tmp_path, log)
    candidate = (SOURCE % str(log)).replace('"extension_echo"', '"candidate_echo"').replace(
        'note("activate")', 'raise RuntimeError("synthetic activation failure")',
    )

    original = entry.read_bytes()

    def reload_failed_candidate():
        entry.write_text(candidate, encoding="utf-8")
        return "/reload"

    budgets, main_tools = [], []
    call_context = SummaryContext.__call__

    async def observe_budget(context, messages, tools):
        if any(item["text"] == "carry source" for item in context.branch_summaries):
            budgets.append(tools)
        return await call_context(context, messages, tools)

    async def stream(messages, tools, **options):
        if tools:
            main_tools.append(tools)
            assert "carry source" in json.dumps(messages)
        yield StreamEvent("text_delta", text="reply" if tools else "carry source")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(SummaryContext, "__call__", observe_budget)
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    def restore_and_switch():
        entry.write_bytes(original)
        return f"/open {b if target == 'id' else 'last'} --summary"

    scripted_prompt(monkeypatch, [reload_failed_candidate, restore_and_switch, "land on target", "/exit"])
    await cli.chat(config, session_id=a)

    assert "保留上一份可用实例" in capsys.readouterr().out
    assert len(main_tools) == 1
    assert budgets == [main_tools[0], main_tools[0]]
    names = {schema["function"]["name"] for schema in main_tools[0]}
    assert "extension_echo" in names and "candidate_echo" not in names
    assert store.load(b).messages[-2]["content"] == "land on target"
    assert store.branch_info(b)["summaries"][0]["source"]["session_id"] == a


@pytest.mark.parametrize("outcome", ["model_length", "cancelled", "summary_context_overflow"])
async def test_unsuccessful_switch_keeps_current_branch_usable(branches, monkeypatch, tmp_path, capsys, outcome):
    config, store = branches
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1)
    before = store.load(b)

    async def stream(messages, tools, **options):
        if not tools and outcome == "cancelled":
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
            await asyncio.Event().wait()
        if not tools and outcome == "model_length":
            yield StreamEvent("done", finish_reason="length")
            return
        yield StreamEvent("text_delta", text="reply" if tools else "oversized " * 4000)
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    scripted_prompt(monkeypatch, [f"/open {b} --summary", "still on A", "/exit"])
    await cli.chat(config, session_id=a)
    assert store.load(a).messages[-2]["content"] == "still on A"
    assert store.load(b) == before and not store.branch_info(b)["summaries"]
    with store.claim(a), store.claim(b):
        assert store.pending(a) is None and store.pending(b) is None
    output = capsys.readouterr().out
    assert "仍在原分支" in output
    assert ("已取消" if outcome == "cancelled" else outcome) in output


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
async def test_repeat_switch_reuses_or_replaces_summary_and_preserves_fork_plan(
    branches, monkeypatch, tmp_path, store_type,
):
    config, _ = branches
    store = store_type(config.session_dir)
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1, summary=True)
    original_info = store.branch_info(b)
    before = store.load(b)
    calls = []

    async def stream(messages, tools, **options):
        calls.append(messages)
        yield StreamEvent("text_delta", text=f"summary-{len(calls)}")
        yield StreamEvent("usage", usage=Usage(7, 2))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    first = await app.summarize_branch(b, config, store=store, leaving=a)
    assert await app.summarize_branch(b, config, store=store, leaving=a) == first
    assert len(calls) == 1
    followup(store, a, "new source question", "new source answer")
    assert (await app.summarize_branch(b, config, store=store, leaving=a))["text"] == "summary-2"
    info = store.branch_info(b)
    assert info["source"] == original_info["source"] and info["result"] is None
    assert [item["text"] for item in info["summaries"]] == ["summary-2"]
    assert store.load(b).messages == before.messages and store.load(b).step == before.step
    assert store.load(b).tokens_in == before.tokens_in + 14
    copy = store.fork(b, turn=1)
    assert store.branch_info(copy)["summaries"] == info["summaries"]


async def test_same_history_cross_workspace_and_lock_do_not_request_model(branches, monkeypatch, tmp_path):
    config, store = branches
    a, _, _ = history(store, tmp_path)
    b = store.fork(a)
    other = tmp_path / "other"
    other.mkdir()
    c, _, _ = history(store, other)

    def unexpected(*args, **kwargs):
        pytest.fail("should not call a model")

    monkeypatch.setattr(app.requests, "stream_chat", unexpected)
    assert not (await app.summarize_branch(b, config, store=store, leaving=a))["text"]
    with pytest.raises(ValueError, match="同一工作区"):
        await app.summarize_branch(c, config, store=store, leaving=a)
    with store.claim(a), pytest.raises(RuntimeError, match="另一个进程"):
        await app.summarize_branch(b, config, store=store, leaving=a)



async def test_candidate_budget_excludes_covered_fork_summary(branches, monkeypatch, tmp_path):
    config, store = branches
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1, summary=True)
    old = {"source": store.branch_info(b)["source"], "text": "old " * 5000,
           "error": "", "model": "mock-model", "tokens_in": 7, "tokens_out": 2, "usage_known": True}
    with store.claim(b):
        store.save_branch_summary(b, old)
    followup(store, a, "new source question", "new source answer")
    before = store.load(b)

    async def stream(messages, tools, **options):
        yield StreamEvent("text_delta", text="updated " * 2000)
        yield StreamEvent("usage", usage=Usage(8, 3))
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    current = await app.summarize_branch(b, config, store=store, leaving=a)
    assert not current["error"]
    assert store.branch_info(b) == {"source": old["source"], "result": old, "summaries": [current]}
    assert store.load(b).messages == before.messages
    assert store.load(b).tokens_in == before.tokens_in + 8
    assert store.load(b).tokens_out == before.tokens_out + 3


def test_replay_preserves_uncovered_old_ranges_and_sources(branches, tmp_path):
    _, store = branches
    a, _, _ = history(store, tmp_path)
    b = store.fork(a, turn=1, summary=True)
    plan = store.branch_info(b)["source"]
    original = {"source": plan, "text": "covered fork summary", "error": "", "model": "mock-model",
                "tokens_in": 1, "tokens_out": 1, "usage_known": True}

    def item(label, start, end, session_id=a):
        return {**original, "text": label, "source": {**plan, "session_id": session_id, "start": start, "end": end}}

    retained = [
        item("partial", 4, 6),
        item("disjoint", 0, 2),
        item("empty range", 5, 5),
        item("other source", 5, 7, "f" * 32),
    ]
    covering = item("covering switch summary", 5, 9)
    log = store.root / f"{b}.jsonl"
    with store.claim(b):
        store.save_branch_summary(b, original)
        for part in retained:
            store.save_branch_summary(b, part, switching=True)
        for error in ("cancelled", "summary_context_overflow"):
            store.save_branch_summary(b, {**covering, "text": "", "error": error}, switching=True)
            assert store.branch_info(b)["summaries"] == [original, *retained]
        old_bytes = log.read_bytes()
        store.save_branch_summary(b, covering, switching=True)

    assert log.read_bytes().startswith(old_bytes)
    info = SessionStore(store.root).branch_info(b)
    assert info == {"source": plan, "result": original, "summaries": [*retained, covering]}
    imported = store.import_session(store.export(b, tmp_path / "overlap.jsonl"))
    assert store.branch_info(imported) == info
