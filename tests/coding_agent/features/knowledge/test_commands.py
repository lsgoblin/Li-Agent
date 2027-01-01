"""隔离目录中的命令验收。拒绝网络访问，模型回答另用真实 API 测试。"""

import asyncio
from dataclasses import replace
import multiprocessing
from pathlib import Path
import sqlite3
from threading import Event

import pytest

from coding_agent.host import runtime as app
from coding_agent.host import requests
from coding_agent.plugins.knowledge.commands import manage
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.knowledge import knowledge_sources as sources
from coding_agent.plugins.knowledge.knowledge_store import KnowledgeStore

ORIGINAL = "# 发布回退\n回退前先暂停发布队列。\n核对上一版本的构建编号。"


@pytest.fixture
def chat(tmp_path, monkeypatch):
    home, root = tmp_path / "home", tmp_path / "A"
    (root / "docs").mkdir(parents=True)
    (root / "docs/release.md").write_text(ORIGINAL, encoding="utf-8-sig")
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(requests, "configured_stream", lambda *_: pytest.fail("未经授权的模型请求"))
    config = Config("synthetic-only", "http://localhost:1", "fixture", workspace=str(root),
                    session_dir=str(root / "logs"), no_skills=True)
    store = SessionStore(config.session_dir)
    return dict(config=config, store=store, session_id=None, temporary=False, state={})


def root(chat):
    return Path(chat["config"].workspace)


def db(chat):
    return KnowledgeStore(chat["config"], chat["temporary"], chat["state"])


async def confirm(chat, command="preview docs"):
    result = await manage(command, **chat)
    assert "确认请执行 /knowledge " in result, result
    return result.rsplit("/knowledge ", 1)[1]


async def build(chat):
    return await manage(await confirm(chat), **chat)


@pytest.mark.parametrize("policy", [dict(disabled_plugins=("builtin.knowledge",)),
                                    dict(enabled_plugins=("builtin.filesystem",))])
async def test_disabled_commands_cannot_consume_an_old_confirmation(chat, policy):
    restricted = dict(chat, config=replace(chat["config"], **policy))
    index = await confirm(chat)
    with pytest.raises(ValueError, match="builtin.knowledge"):
        await manage(index, **restricted)
    assert "pending" not in chat["state"] and not db(chat).path.exists()
    await build(chat)
    send = await confirm(chat, "ask 回退")
    with pytest.raises(ValueError, match="builtin.knowledge"):
        await manage(send, **restricted)
    with pytest.raises(ValueError, match="确认码"):
        await manage(send, **chat)
    assert "docs/release.md" in await manage("list", **chat)


async def test_no_side_effects_and_file_selection(chat, monkeypatch):
    state = chat["state"]
    state["pending"] = object()
    before = state.copy()
    assert "本地" in await manage("", config=None, store=None, session_id=None, temporary=False, state=state)
    assert state == before
    assert "尚无" in await manage("list", **chat)
    assert "未找到" in await manage("search 回退", **chat)
    assert not db(chat).path.parent.exists()
    with monkeypatch.context() as mp:
        mp.setattr(sources, "open_regular", lambda *_: pytest.fail("预览读取了正文"))
        command = await confirm(chat)
    (root(chat) / "docs/later.md").write_text("未选择文件")
    assert "新增 1" in await manage(command, **chat)
    assert "未变 1" in await manage("refresh", **chat)
    assert await manage("list", **chat) == "docs/release.md"
    with pytest.raises(ValueError, match="确认码"):
        await manage(command, **chat)
    assert "未找到" in await manage("ask 完全陌生", **chat)
    assert "pending" not in state
    assert ORIGINAL.encode() not in db(chat).path.read_bytes()


async def test_incremental_isolation_and_invalidation(chat, tmp_path, monkeypatch):
    second = tmp_path / "B"
    (second / "docs").mkdir(parents=True)
    (second / "docs/release.md").write_text("B_ONLY 不暂停发布队列")
    other = dict(chat, config=chat["config"].for_workspace(second), state={})
    await build(other)
    assert "未找到" in await manage("search 暂停发布队列", **chat)
    await build(chat)
    result = await manage("search 暂停发布队列", **chat)
    assert "docs/release.md:1-3" in result and "B_ONLY" not in result
    assert "B_ONLY" in await manage("search 暂停发布队列", **other)
    assert db(chat).path != db(other).path
    initial = db(chat).load()
    with monkeypatch.context() as mp:
        mp.setattr(sources, "index_document", lambda *_a, **_k: pytest.fail("重复分段"))
        assert "未变 1" in await build(chat)
    assert db(chat).load() == initial
    assert await manage("search 暂停发布队列", **chat) == result

    path = root(chat) / "docs/release.md"
    path.write_text(ORIGINAL.replace("暂停发布队列", "冻结变更窗口"))
    assert "来源失效" in await manage("search 暂停", **chat)
    assert "修改 1" in await manage("refresh", **chat)
    assert "未找到" in await manage("search 暂停", **chat)
    assert "冻结变更窗口" in await manage("search 冻结", **chat)
    with pytest.raises(ValueError, match="版本"):
        db(chat).publish(initial, {}, lambda: None)
    path.unlink()
    path.symlink_to(second / "docs/release.md")
    assert "来源失效" in await manage("search 冻结", **chat)
    assert "链接" in await manage("refresh", **chat)
    path.unlink()
    assert "删除 1" in await manage("refresh", **chat)
    assert not db(chat).load().docs


async def test_filtered_files_and_rebuild(chat, monkeypatch):
    workspace = root(chat)
    docs = workspace / "docs"
    for name in (".hidden", ".git", "logs", "credentials", "sessions"):
        (workspace / name).mkdir()
        (workspace / name / "private.txt").write_text("forbidden")
    (workspace / "link").symlink_to(docs)
    (docs / "nested").symlink_to(workspace.parent)
    (docs / "bad.txt").write_bytes(b"\xff")
    (docs / "binary.md").write_bytes(b"\x00")
    (docs / "notes.txt").write_text(chat["config"].api_key)
    (docs / "password.md").write_text("forbidden")
    (docs / "too.txt").write_bytes(b"X" * (sources.MAX_FILE + 1))
    (docs / "x.rst").write_text("forbidden")
    (docs / "hard.md").write_text("forbidden")
    (docs / "hard2.md").hardlink_to(docs / "hard.md")
    (docs / "denied.txt").write_text("forbidden")
    original = sources.open_regular

    def denied(path):
        if path.name == "denied.txt":
            raise PermissionError("SENSITIVE")
        return original(path)

    monkeypatch.setattr(sources, "open_regular", denied)
    preview = await manage("preview .", **chat)
    assert "private" not in preview and "password.md" not in preview and "单文件超限" in preview
    result = await manage(preview.rsplit("/knowledge ", 1)[1], **chat)
    assert all(label in result for label in ("UTF-8 解码失败", "二进制", "疑似凭据", "无法读取"))
    assert "SENSITIVE" not in result
    assert await manage("list", **chat) == "docs/release.md"
    path = db(chat).path
    assert chat["config"].api_key.encode() not in path.read_bytes()
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE sources SET chunks='[]'")
    connection.close()
    with pytest.raises(ValueError, match="clear"):
        await manage("search 发布", **chat)
    await manage(await confirm(chat, "clear"), **chat)
    assert not path.exists() and (docs / "release.md").exists()
    assert "新增 1" in await build(chat)


@pytest.mark.parametrize("name", ["/etc/passwd", "../A", "C:drive.txt", r"\\share\file", "x:alt.md"])
async def test_nonrelative(chat, name):
    with pytest.raises(ValueError, match="相对路径"):
        await manage("preview " + name, **chat)


async def test_budget_revocation_and_replay(chat):
    await build(chat)
    small = replace(chat["config"], context_token_budget=50, context_safety_margin=1, max_output_tokens=12)
    assert "预算不足" in await manage("ask 回退", **dict(chat, config=small))
    assert "pending" not in chat["state"]
    send = await confirm(chat, "ask 回退")
    assert ORIGINAL not in repr(chat["state"])
    await manage("remove docs", **dict(chat, state={}))
    with pytest.raises(ValueError, match="失效"):
        await manage(send, **chat)
    assert "未找到" in await manage("search 回退", **chat)
    await build(chat)
    send = await confirm(chat, "ask 回退")
    (root(chat) / "docs/release.md").write_text("replacement")
    with pytest.raises(ValueError, match="失效"):
        await manage(send, **chat)
    with pytest.raises(ValueError, match="确认码"):
        await manage(send, **chat)


async def test_session_and_policy_binding(chat):
    cfg, store = chat["config"], chat["store"]
    first, second = (store.new_session("hello", workspace=cfg.workspace) for _ in range(2))
    chat["session_id"] = first
    index = await confirm(chat)
    with pytest.raises(ValueError, match="失效"):
        await manage(index, **dict(chat, session_id=second))
    await build(chat)
    for cfg2 in (replace(cfg, allowed_tools=()), replace(cfg, disabled_plugins=("builtin.filesystem",)),
                 replace(cfg, base_url="https://example.invalid"), replace(cfg, model="other")):
        send = await confirm(chat, "ask 回退")
        with pytest.raises(ValueError):
            await manage(send, **dict(chat, config=cfg2))
    child = store.new_session("child", workspace=cfg.workspace, delegated_from=first)
    with pytest.raises(ValueError, match="会话"):
        await manage("search 回退", **dict(chat, session_id=child))
    send = await confirm(chat, "ask 回退")
    chat["state"]["pending"] = replace(chat["state"]["pending"], expires=0)
    with pytest.raises(ValueError, match="失效"):
        await manage(send, **chat)
    assert store.metrics(first) == []


async def test_temporary_and_request_limits(chat):
    cfg = replace(chat["config"], max_model_requests=1, security_audit=True)
    store = MemorySessionStore(cfg.session_dir)
    chat.update(config=cfg, temporary=True, store=store)
    await build(chat)
    assert "暂停" in await manage("search 回退", **chat)
    assert "未找到" in await manage("search 回退", **dict(chat, state={}))
    with pytest.raises(ValueError, match="先打开会话"):
        await manage("ask 回退", **chat)
    sid = store.new_session("synthetic", workspace=cfg.workspace)
    chat["session_id"] = sid
    async with Security(store, sid, cfg).guard("model", "main"):
        pass
    with pytest.raises(ValueError, match="预算"):
        await manage(await confirm(chat, "ask 回退"), **chat)
    assert security_report(store, sid)["model"] == 1
    assert not db(chat).path.parent.exists()
    assert not store.root.exists()


async def test_interrupted_publish_keeps_old_version(chat, monkeypatch):
    await build(chat)
    previous = db(chat).load()
    (root(chat) / "docs/release.md").write_text("新版本")
    started, proceed = Event(), Event()
    original = KnowledgeStore.publish

    def pause(self, base, docs, check):
        def delayed():
            started.set()
            assert proceed.wait(5)
            check()
        original(self, base, docs, delayed)

    monkeypatch.setattr(KnowledgeStore, "publish", pause)
    task = asyncio.create_task(manage("refresh", **chat))
    assert await asyncio.to_thread(started.wait, 5)
    task.cancel()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert db(chat).load() == previous
    assert "失效" in await manage("search 回退", **chat)


def _delayed_publish(config, home, channel):
    Path.home = lambda: home
    catalog = KnowledgeStore(config, False, {})
    old = catalog.load()
    channel.send(old.version)
    channel.recv()
    try:
        catalog.publish(old, {}, lambda: None)
    except ValueError as exc:
        channel.send(str(exc))


async def test_two_processes_reject_stale_refresh(chat):
    await build(chat)
    ctx = multiprocessing.get_context("spawn")
    here, there = ctx.Pipe()
    job = ctx.Process(target=_delayed_publish, args=(chat["config"], Path.home(), there))
    job.start()
    try:
        assert here.poll(10) and here.recv() == db(chat).load().version
        (root(chat) / "docs/release.md").write_text("冻结窗口")
        await manage("refresh", **chat)
        here.send(True)
        assert here.poll(10) and "版本" in here.recv()
        job.join(5)
        assert job.exitcode == 0
        assert "冻结窗口" in await manage("search 冻结", **chat)
    finally:
        here.close()
        there.close()
        if job.is_alive():
            job.terminate()
            job.join()


@pytest.mark.parametrize("temporary", [True, False])
async def test_clear_invalidates_even_pre_creation_preview(chat, temporary):
    chat["temporary"] = temporary
    first = await confirm(chat)
    preview = chat["state"]["pending"]
    await build(chat)
    await manage(await confirm(chat, "clear"), **chat)
    chat["state"]["pending"] = preview
    with pytest.raises(ValueError, match="失效"):
        await manage(first, **chat)
    assert "新增 1" in await build(chat)


async def test_boundaries_timeout_corrupt_input_and_hidden_secrets(chat, monkeypatch):
    with monkeypatch.context() as mp:
        mp.setattr(sources, "MAX_SECONDS", -1)
        with pytest.raises(ValueError, match="超时"):
            await manage("preview docs", **chat)
    for field in ("MAX_ENTRIES", "MAX_TOTAL"):
        with monkeypatch.context() as mp:
            mp.setattr(sources, field, 1)
            with pytest.raises(ValueError, match="超限"):
                await manage("preview docs", **chat)
    path = root(chat) / "docs/release.md"
    index = await confirm(chat)
    path.write_text("回退流程已变化")
    with pytest.raises(ValueError, match="重新预览"):
        await manage(index, **chat)
    await build(chat)
    previous = db(chat).load()
    path.write_bytes(b"\xfe")
    assert "解码失败" in await manage("refresh", **chat)
    assert db(chat).load() == previous
    assert "来源失效" in await manage("search 回退", **chat)
    with pytest.raises(ValueError, match="凭据"):
        await manage("ask 回退 token=synthetic", **chat)
    assert "pending" not in chat["state"]


async def test_blocked_index_path_and_output_race(chat, monkeypatch, tmp_path):
    path = db(chat).path
    elsewhere = tmp_path / "unrelated"
    elsewhere.write_text("retained")
    path.parent.mkdir(parents=True)
    path.symlink_to(elsewhere)
    with pytest.raises(ValueError, match="不安全"):
        await manage("clear", **chat)
    assert elsewhere.read_text() == "retained"
    path.unlink()
    await build(chat)
    read = sources.Sources.current

    def change(self, doc):
        result = read(self, doc)
        (root(chat) / doc.path).write_text("changed")
        return result

    monkeypatch.setattr(sources.Sources, "current", change)
    with pytest.raises(ValueError, match="变化"):
        await manage("search 回退", **chat)


@pytest.mark.parametrize("stop", [False, True])
async def test_last_scan_rechecks_earlier_hit_and_permissions(chat, monkeypatch, stop):
    (root(chat) / "docs/z.md").write_text("不相关资料", encoding="utf-8")
    await build(chat)
    code = await confirm(chat, "ask 回退")
    read = sources.Sources.current
    scans = 0

    def change(self, doc):
        nonlocal scans
        result = read(self, doc)
        if doc.path == "docs/z.md":
            scans += 1
            if scans == 2:  # 在插件决策之后、进入传输层之前改变先前命中的来源或权限。
                if stop:
                    (Path.home() / ".coding-agent/STOP").touch()
                else:
                    (root(chat) / "docs/release.md").write_text("已失效", encoding="utf-8")
        return result

    monkeypatch.setattr(sources.Sources, "current", change)
    with pytest.raises(ValueError, match="未获准" if stop else "变化"):
        await manage(code, **chat)
    assert scans == 2 and "pending" not in chat["state"]


async def test_host_secret_in_document_question_and_rotated_after_preview(chat, monkeypatch):
    marker = "synthetic-rpc-value-109372"
    (root(chat) / "docs/release.md").write_text(ORIGINAL + "\n" + marker, encoding="utf-8")
    monkeypatch.setenv("AGENT_RPC_TOKEN", marker)
    assert "疑似凭据" in await build(chat)
    assert not db(chat).load().docs
    with pytest.raises(ValueError, match="凭据"):
        await manage(f"ask 回退 {marker}", **chat)
    monkeypatch.delenv("AGENT_RPC_TOKEN")
    await build(chat)
    code = await confirm(chat, "ask 回退")
    monkeypatch.setenv("AGENT_RPC_TOKEN", marker)
    with pytest.raises(ValueError, match="失效"):
        await manage(code, **chat)
    assert marker not in await manage("search 回退", **chat)


async def test_revocation_after_plugin_decision_before_network(chat, monkeypatch):
    await build(chat)
    code = await confirm(chat, "ask 回退")

    async def revoke(self, *_args, **_kwargs):
        await manage("remove docs", **dict(chat, state={}))
        return True

    monkeypatch.setattr(app.PluginEvents, "allow", revoke)
    with pytest.raises(ValueError, match="失效"):
        await manage(code, **chat)


async def test_cancel_waits_for_transport_and_releases_claim(chat, monkeypatch):
    cfg = replace(chat["config"], security_audit=True, max_parallel_calls=1)
    sid = chat["store"].new_session("local", workspace=cfg.workspace)
    chat.update(config=cfg, session_id=sid)
    await build(chat)
    sent, closed = asyncio.Event(), asyncio.Event()

    async def block(*_args):
        try:
            sent.set()
            yield await asyncio.Future()
        finally:
            closed.set()

    monkeypatch.setattr(requests, "configured_stream", lambda *_: block)
    code = await confirm(chat, "ask 回退")
    task = asyncio.create_task(manage(code, **chat))
    await asyncio.wait_for(sent.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    assert security_report(chat["store"], sid)["parallel"] == 0
    with chat["store"].claim(sid):
        assert chat["store"].metrics(sid)[0]["outcome"] == "cancelled"
    with pytest.raises(ValueError, match="确认码"):
        await manage(code, **chat)


async def test_confirmation_binds_question_even_when_retrieval_is_identical(chat):
    await build(chat)
    code = await confirm(chat, "ask 回退")
    pending = chat["state"]["pending"]
    chat["state"]["pending"] = replace(pending, data=("回退 ", pending.data[1]))
    with pytest.raises(ValueError, match="失效"):
        await manage(code, **chat)
    assert "pending" not in chat["state"]
