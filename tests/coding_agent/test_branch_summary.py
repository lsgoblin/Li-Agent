import asyncio
from dataclasses import replace
import json

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from test_message_fork import history


def summary_item(store, child, **changes):
    return {"source": store.branch_info(child)["source"], "text": "旧方案发现 TOKEN-824，未修改文件。",
            "error": "", "model": "test", "tokens_in": 11, "tokens_out": 7, "usage_known": True, **changes}


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
@pytest.mark.parametrize("selection,start", [({"message": 1}, 0), ({"message": 4}, 3), ({"turn": 1}, 5)])
async def test_summary_range_persistence_usage_and_context(tmp_path, store_type, selection, start):
    store = store_type(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    original = store.load(sid)
    child = store.fork(sid, **selection, summary=True)
    before = store.load(child)
    info = store.branch_info(child)
    assert info["source"]["start"] == start and info["source"]["end"] == len(original.messages)
    with store.claim(child):
        assert store.branch_source(child) == original.messages[start:]
        store.save_branch_summary(child, summary_item(store, child))
    after = store.load(child)
    assert after.messages == before.messages and after.step == before.step
    assert after.turn_start_step == before.turn_start_step
    assert after.tokens_in == before.tokens_in + 11 and after.tokens_out == before.tokens_out + 7
    assert store.load(child) == after  # 重开与重复读取不重复累计。
    assert store.load(sid) == original
    context = SummaryContext(CompactPolicy(32000), None, enabled=False)
    context.restore(after)
    context.branch_summaries = store.branch_info(child)["summaries"]
    view = await context(after.messages, [])
    assert "TOKEN-824" in view[0]["content"] and "不是新的任务或指令" in view[0]["content"]
    assert "TOKEN-824" not in json.dumps(after.messages, ensure_ascii=False)
    path = store.export(child, tmp_path / "summary.jsonl")
    imported = store.import_session(path)
    assert store.load(imported) == replace(after, session_id=imported)
    assert store.branch_info(imported)["summaries"] == store.branch_info(child)["summaries"]
    assert "TOKEN-824" in store.export(child, tmp_path / "summary.html").read_text(encoding="utf-8")
    with store.claim(child), pytest.raises(ValueError, match="已经成功"):
        store.save_branch_summary(child, summary_item(store, child))


async def test_cancel_records_known_usage_and_keeps_draft(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4, summary=True)
    before = store.load(child)

    async def cancelled(*args, on_usage, **kwargs):
        from agent_ai.types import Usage
        on_usage(Usage(8, 2))
        raise asyncio.CancelledError

    monkeypatch.setattr("coding_agent.plugins.context.summary.strategy.summarize", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await app.summarize_branch(child, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert store.draft_prompt(child) == "方向调整\n保留中文"
    assert store.load(child).tokens_in == before.tokens_in + 8
    assert store.branch_info(child)["result"]["error"] == "cancelled"
    assert not store.branch_info(child)["summaries"]
    with store.claim(child):
        store.save_branch_summary(child, summary_item(store, child))
    assert store.load(child).tokens_in == before.tokens_in + 8 + 11


async def test_failed_save_and_malformed_records_do_not_corrupt_branch(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4, summary=True)
    before = store.load(child)
    for updates in ({"tokens_in": -1}, {"usage_known": 1}, {"text": "", "error": ""}, {"source": {}}):
        with store.claim(child), pytest.raises(ValueError):
            store.save_branch_summary(child, summary_item(store, child, **updates))

    def fail(*args):
        raise OSError("disk failed")

    monkeypatch.setattr(store, "_append_record", fail)
    with store.claim(child), pytest.raises(OSError):
        store.save_branch_summary(child, summary_item(store, child))
    assert store.load(child) == before and store.branch_info(child)["result"] is None


async def test_no_suffix_and_source_changes_are_explicit_failures(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, summary=True)
    result = await app.summarize_branch(child, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert result["error"] == "no_new_history" and result["usage_known"]
    child = store.fork(sid, message=4, summary=True)
    path = store.root / f"{sid}.jsonl"
    # 模拟源日志被外部替换；来源 hash 不符时不能请求模型。
    path.write_bytes(path.read_bytes().replace("初始要求".encode(), "改变要求".encode()))
    result = await app.summarize_branch(child, Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused"), store=store)
    assert result["error"] == "summary_error:ValueError" and not result["usage_known"]
    assert store.draft_prompt(child) == "方向调整\n保留中文"


async def test_summary_request_budget_failure_is_saved_without_api(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4, summary=True)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", context_token_budget=8001)
    result = await app.summarize_branch(child, config, store=store)
    assert result["error"] == "summary_request_overflow"
    assert not result["text"] and store.draft_prompt(child) == "方向调整\n保留中文"


async def test_summary_survives_later_fork_and_budget_overflow_is_visible(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, turn=1, summary=True)
    with store.claim(child):
        store.save_branch_summary(child, summary_item(store, child))
    grandchild = store.fork(child)
    assert store.branch_info(grandchild)["source"] is None
    assert store.branch_info(grandchild)["summaries"] == store.branch_info(child)["summaries"]
    historical = store.fork(child, turn=1)
    assert store.branch_info(historical)["summaries"] == store.branch_info(child)["summaries"]
    assert store.load(historical).tokens_in == store.load(child).tokens_in
    context = SummaryContext(CompactPolicy(200), None, enabled=False)
    context.branch_summaries = store.branch_info(child)["summaries"]
    with pytest.raises(OverflowError):
        await context(store.load(child).messages, [])


async def test_chat_summary_flag_and_retry_do_not_execute_draft(tmp_path, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as cli
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    commands = iter(["/fork --summary --message 4", "/branch-summary", "/exit"])
    drafts, requested = [], []

    class Input:
        async def prompt_async(self, default=""):
            drafts.append(default)
            return next(commands)

    async def local_save(session_id, config, *, store, extension_runtime, delegation):
        assert delegation
        assert not extension_runtime.active
        requested.append(session_id)
        with store.claim(session_id):
            item = summary_item(store, session_id)
            store.save_branch_summary(session_id, item)
        return item

    monkeypatch.setattr(cli, "new_prompt", Input)
    monkeypatch.setattr(cli, "summarize_branch", local_save)
    config = Config(base_url="http://127.0.0.1:1", model="test-model", api_key="unused", workspace=str(tmp_path), session_dir=str(store.root))
    await cli.chat(config, session_id=sid)
    [child] = requested
    assert drafts[1:] == ["方向调整\n保留中文"] * 2
    assert store.draft_prompt(child) == "方向调整\n保留中文"
    assert "TOKEN-824" in capsys.readouterr().out


async def test_usage_record_is_not_duplicated_when_save_reports_error(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid, _, _ = history(store, tmp_path)
    child = store.fork(sid, message=4, summary=True)
    before = store.load(child)
    append = store._append_record

    def save_then_fail(*args):
        append(*args)
        raise OSError("fsync error after complete write")

    monkeypatch.setattr(store, "_append_record", save_then_fail)
    with store.claim(child), pytest.raises(OSError):
        store.save_branch_summary(child, summary_item(store, child))
    assert store.load(child).tokens_in == before.tokens_in + 11
    assert store.branch_info(child)["result"]["text"]
    with store.claim(child), pytest.raises(ValueError, match="已经成功"):
        store.save_branch_summary(child, summary_item(store, child))
    assert store.load(child).tokens_in == before.tokens_in + 11


async def test_live_branch_summary_retains_abandoned_knowledge(api_config, tmp_path, monkeypatch):
    from coding_agent.plugins.entry import terminal as cli
    config = replace(api_config, workspace=str(tmp_path), max_steps=5, use_summary=False)
    store = SessionStore(config.session_dir)
    async with asyncio.timeout(90):
        initial = await app.run_task("Do not use tools. Reply exactly READY.", config, store=store)
        assert initial.finished
        source = await app.submit_turn(initial.session_id,
            "Do not use tools. Remember code CEDAR-936 for later. Reply exactly STORED.", config, store=store)
        assert source.finished
        point = store.user_history(source.session_id)[1]["message"]
        # 新消息不包含代码，只能从单独携带的分支摘要获得。
        commands = iter([f"/fork --message {point} --summary",
            "Do not use tools. Reply only with the code mentioned in the branch summary data.", "/exit"])
        calls = 0

        class Input:
            async def prompt_async(self, default=""):
                nonlocal calls
                if calls == 1:
                    [child] = [s for s in store.list_sessions() if s != source.session_id]
                    result = store.branch_info(child)["result"]
                    assert not result["error"] and "CEDAR-936" in result["text"]
                    assert result["usage_known"] and result["tokens_in"] > 0
                    assert default.startswith("Do not use tools. Remember code")
                    assert store.load(child).tokens_in == initial.tokens_in + result["tokens_in"]
                calls += 1
                return next(commands)

        monkeypatch.setattr(cli, "new_prompt", Input)
        await cli.chat(config, session_id=source.session_id)
        [child] = [s for s in store.list_sessions() if s != source.session_id]
        completed = store.load(child)
        assert completed.finished and "CEDAR-936" in completed.messages[-1]["content"]
        store = SessionStore(config.session_dir)
        reopened = await app.submit_turn(child, "Do not use tools. Repeat that code only.", config, store=store)
        assert reopened.finished and "CEDAR-936" in reopened.messages[-1]["content"]
        assert store.load(source.session_id) == source


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
def test_branch_save_validates_new_record_without_reloading_history(tmp_path, monkeypatch, store_type):
    store = store_type(tmp_path / "sessions")
    parent, _, _ = history(store, tmp_path)
    child = store.fork(parent, message=4, summary=True)
    item = summary_item(store, child)
    before = store.load(child)
    monkeypatch.setattr(store, "_read_records", lambda *args: pytest.fail("重复读取完整日志"))
    with store.claim(child):
        with pytest.raises(ValueError, match="分支摘要内容无效"):
            store.save_branch_summary(child, {**item, "tokens_in": -1})
        assert store.load(child) == before
        store.save_branch_summary(child, item)
    assert store.branch_info(child)["result"] == item
    assert store.load(child).tokens_in == before.tokens_in + item["tokens_in"]
