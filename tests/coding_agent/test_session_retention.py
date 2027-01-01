"""会话保留期、归档与清理；只使用临时合成会话，不请求模型。"""

import json
import os
import subprocess
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone

import pytest
from typer.testing import CliRunner

from agent_core.state import AgentState
from coding_agent.host.main import app
from coding_agent.host.session import store as session
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore

runner = CliRunner()
NOW = datetime.now(timezone.utc).replace(microsecond=0)
DAY = 86_400


def age(path, days):
    stamp = int((NOW.timestamp() - days * DAY) * 1_000_000_000)
    os.utime(path, ns=(stamp, stamp))


def finished(store, task="任务", workspace=None):
    session_id = store.new_session(task, workspace=workspace)
    state = AgentState(
        messages=[{"role": "user", "content": task},
                  {"role": "assistant", "content": "完成"}],
        step=1, finished=True, stop_reason="done",
    )
    store.append_step(session_id, state)
    return session_id


def unfinished(store, reason="requires_approval", task="未完成"):
    session_id = store.new_session(task)
    state = store.load(session_id)
    state.stop_reason = reason
    store.append_step(session_id, state)
    return session_id


def pending(store, task="待核对"):
    session_id = store.new_session(task)
    state = AgentState(
        session_id=session_id, step=1, tokens_in=30, tokens_out=10,
        messages=[
            {"role": "user", "content": task},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call-1", "type": "function",
                 "function": {"name": "edit", "arguments": '{"path":"a.py"}'}},
            ]},
        ],
    )
    store.begin_tools(session_id, state)
    return session_id


def draft(store, tmp_path):
    parent = finished(store, "父会话", workspace=tmp_path)
    return store.fork(parent, message=1)


def navigation(store):
    session_id = store.new_session("导航")
    state = store.load(session_id)
    state.messages.append({"role": "assistant", "content": "阶段结果"})
    state.step = 1
    store.append_step(session_id, state)
    _, valid_end, _, _ = store._read(session_id)
    store._append_record(session_id, valid_end, {"navigation": True})
    return session_id


def corrupt(store):
    session_id = "f" * 32
    (store.root / f"{session_id}.jsonl").write_text(
        '{"version":2,"session_id":"%s","task":"坏"}\n{"bad":\n' % session_id,
        encoding="utf-8",
    )
    return session_id


def test_plan_archives_only_old_finished_sessions(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    done = finished(store, "完成")
    ready = store.new_session("未开始")
    approval = unfinished(store, "requires_approval")
    pend = pending(store)
    nav = navigation(store)
    dr = draft(store, tmp_path)
    bad = corrupt(store)
    young = finished(store, "新完成")
    for session_id in (done, ready, approval, pend, nav, dr, bad):
        age(store.root / f"{session_id}.jsonl", 40)

    plan = store.retention_plan(30, now=NOW)
    by_id = {entry["session_id"]: entry for entry in plan["entries"]}
    assert by_id[done]["eligible"] is True
    assert young not in by_id
    assert by_id[ready]["eligible"] is False and "未完成" in by_id[ready]["reason"]
    assert by_id[approval]["eligible"] is False and "requires_approval" in by_id[approval]["reason"]
    assert by_id[pend]["eligible"] is False and "未决" in by_id[pend]["reason"]
    assert by_id[nav]["eligible"] is False and "历史节点" in by_id[nav]["reason"]
    assert by_id[dr]["eligible"] is False and "分支原文" in by_id[dr]["reason"]
    assert by_id[bad]["eligible"] is False and "无法读取" in by_id[bad]["reason"]


def test_archive_restore_roundtrip_and_archived_listing(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = finished(store, "归档任务", workspace=tmp_path)
    expected = store.load(session_id)
    age(store.root / f"{session_id}.jsonl", 40)

    assert store.archive(session_id, cutoff_ns=store._retention_cutoff(30, NOW)) is True
    assert store.list_sessions() == []
    assert store.list_archived() == [session_id]
    assert store.describe(session_id, archived=True)["name"] == "归档任务"
    assert [entry["session_id"] for entry in store.summaries(archived=True)] == [session_id]

    assert store.restore(session_id) is True
    assert store.list_sessions() == [session_id]
    assert store.list_archived() == []
    assert store.load(session_id) == expected


def test_archive_protects_pending_approval_and_active_lock(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    pend = pending(store)
    approval = unfinished(store)
    done = finished(store)
    for session_id in (pend, approval, done):
        age(store.root / f"{session_id}.jsonl", 40)

    with pytest.raises(ValueError, match="未决"):
        store.archive(pend)
    with pytest.raises(ValueError, match="requires_approval"):
        store.archive(approval)
    with store.claim(done):
        with pytest.raises(RuntimeError, match="另一个进程"):
            store.archive(done)
    assert store.list_sessions() == sorted([pend, approval, done])


def test_prune_cli_dry_run_limit_and_idempotent(tmp_path):
    root = tmp_path / "sessions"
    store = SessionStore(root)
    session_ids = [finished(store, f"任务{index}") for index in range(3)]
    for offset, session_id in enumerate(session_ids):
        age(root / f"{session_id}.jsonl", 40 + offset)

    preview = runner.invoke(app, ["prune", "--older-than", "30", "--dry-run",
                                  "--limit", "2", "--sessions-dir", str(root)])
    assert preview.exit_code == 0, preview.output
    assert len(store.list_sessions()) == 3
    assert preview.output.count("可归档") == 2

    limited = runner.invoke(app, ["prune", "--older-than", "30", "--limit", "2",
                                  "--sessions-dir", str(root)])
    assert limited.exit_code == 0, limited.output
    assert len(store.list_archived()) == 2
    assert len(store.list_sessions()) == 1

    remaining = runner.invoke(app, ["prune", "--older-than", "30", "--sessions-dir", str(root)])
    assert remaining.exit_code == 0, remaining.output
    assert len(store.list_archived()) == 3
    assert store.list_sessions() == []

    repeated = runner.invoke(app, ["prune", "--older-than", "30", "--sessions-dir", str(root)])
    assert repeated.exit_code == 0, repeated.output
    assert len(store.list_archived()) == 3

    listing = runner.invoke(app, ["sessions", "--archived", "--sessions-dir", str(root)])
    assert listing.exit_code == 0, listing.output
    assert all(session_id in listing.output for session_id in store.list_archived())

    archived_id = store.list_archived()[0]
    restored = runner.invoke(app, ["restore", archived_id, "--sessions-dir", str(root)])
    assert restored.exit_code == 0, restored.output
    assert archived_id in store.list_sessions()


def test_prune_reports_locked_session_and_keeps_it(tmp_path):
    root = tmp_path / "sessions"
    store = SessionStore(root)
    locked = finished(store, "锁定")
    moved = finished(store, "可归档")
    for session_id in (locked, moved):
        age(root / f"{session_id}.jsonl", 40)

    with store.claim(locked):
        result = runner.invoke(app, ["prune", "--older-than", "30", "--sessions-dir", str(root)])
    assert result.exit_code == 1, result.output
    assert locked in store.list_sessions()
    assert moved in store.list_archived()
    assert "失败" in result.output and "另一个进程" in result.output


def test_prune_partial_failure_keeps_failed_session_intact(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    store = SessionStore(root)
    first = finished(store, "先归档")
    failing = finished(store, "移动失败")
    for session_id in (first, failing):
        age(root / f"{session_id}.jsonl", 40)
    before = (root / f"{failing}.jsonl").read_bytes()
    real_replace = os.replace

    def fail_one(source, target):
        if str(target).endswith(f"{failing}.jsonl"):
            raise OSError("injected move failure")
        return real_replace(source, target)

    monkeypatch.setattr("coding_agent.host.session.store.os.replace", fail_one)
    result = runner.invoke(app, ["prune", "--older-than", "30", "--sessions-dir", str(root)])
    assert result.exit_code == 1, result.output
    assert failing in store.list_sessions()
    assert (root / f"{failing}.jsonl").read_bytes() == before
    assert first in store.list_archived()


def test_purge_deletes_only_old_archived_sessions(tmp_path):
    root = tmp_path / "sessions"
    store = SessionStore(root)
    active = finished(store, "活动")
    archived = finished(store, "归档")
    for session_id in (active, archived):
        age(root / f"{session_id}.jsonl", 40)
    store.archive(archived, cutoff_ns=store._retention_cutoff(30, NOW))

    result = runner.invoke(app, ["prune", "--older-than", "30", "--purge",
                                 "--sessions-dir", str(root)])
    assert result.exit_code == 0, result.output
    assert store.list_archived() == ([] if os.name == "nt" else [archived])
    assert store.list_sessions() == [active]
    assert (root / f"{active}.jsonl").exists()


def test_retention_plan_honors_workspace_scope(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    first = finished(store, "一", workspace=one)
    second = finished(store, "二", workspace=two)
    for session_id in (first, second):
        age(store.root / f"{session_id}.jsonl", 40)

    result = runner.invoke(app, ["prune", "--older-than", "30", "--workspace", str(one),
                                 "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    assert store.list_sessions() == [second]
    assert store.list_archived() == [first]


def test_preview_is_read_only_and_cutoff_is_strict(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    old = finished(store)
    boundary = finished(store)
    age(store._path(old), 31)
    age(store._path(boundary), 30)
    before = {path.name: path.read_bytes() for path in store.root.iterdir()}

    plan = store.retention_plan(30, now=NOW)
    assert [entry["session_id"] for entry in plan["entries"]] == [old]
    result = runner.invoke(app, ["prune", "--older-than", "30", "--dry-run",
                                 "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    assert {path.name: path.read_bytes() for path in store.root.iterdir()} == before


def test_archive_rejects_truncated_finished_log_and_changed_candidate(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    broken, changed = finished(store), finished(store)
    with store._path(broken).open("ab") as file:
        file.write(b'{"pending":')
    for session_id in (broken, changed):
        age(store._path(session_id), 40)

    plan = store.retention_plan(30, now=NOW)
    candidates = [entry for entry in plan["entries"] if entry["eligible"]]
    assert [entry["session_id"] for entry in candidates] == [changed]
    store.set_name(changed, "改名")
    age(store._path(changed), 40)
    with pytest.raises(ValueError, match="预览后"):
        store.archive(changed, cutoff_ns=plan["cutoff_ns"], stamp=candidates[0]["stamp"])
    with pytest.raises(ValueError, match="不完整尾行"):
        store.archive(broken)
    assert store.list_archived() == []


@pytest.mark.parametrize("location", ["archive", "log", "lock"])
def test_retention_leaves_link_targets_intact(tmp_path, location):
    store = SessionStore(tmp_path / "sessions")
    session_id = finished(store)
    path = store._path(session_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    if location == "archive":
        link, target = store.root / "archive", outside
    elif location == "log":
        link, target = path, outside / path.name
        path.rename(target)
    else:
        link, target = path.with_suffix(".lock"), outside / "lock"
        target.touch()
    if location == "archive" and os.name == "nt":
        subprocess.run([
            "powershell.exe", "-NoProfile", "-Command",
            "New-Item -ItemType Junction -Path $env:RETENTION_TEST_LINK "
            "-Target $env:RETENTION_TEST_TARGET -ErrorAction Stop | Out-Null",
        ], env={**os.environ, "RETENTION_TEST_LINK": str(link), "RETENTION_TEST_TARGET": str(target)},
            check=True, capture_output=True, timeout=15)
    else:
        try:
            link.symlink_to(target, target_is_directory=location == "archive")
        except OSError as exc:
            pytest.skip(f"无法创建符号链接：{exc}")
    before = {item.name: item.read_bytes() for item in outside.iterdir()}

    with pytest.raises(ValueError):
        store.archive(session_id)
    if location == "archive":
        with pytest.raises(ValueError):
            store.list_archived()
        with pytest.raises(ValueError):
            store.purge(session_id)
    assert {item.name: item.read_bytes() for item in outside.iterdir()} == before


def test_maintenance_preserves_duplicate_and_linked_files(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = finished(store)
    path = store._path(session_id)
    data = path.read_bytes()
    store.archive(session_id)
    archived = store.root / "archive" / path.name
    path.write_bytes(data)
    for action in (store.archive, store.restore, store.purge):
        with pytest.raises(FileExistsError):
            action(session_id)
    assert path.read_bytes() == archived.read_bytes() == data
    path.unlink()
    os.link(archived, tmp_path / "other.jsonl")
    for action in (store.restore, store.purge):
        with pytest.raises(ValueError):
            action(session_id)
    assert archived.read_bytes() == data

    second = finished(store)
    external_lock = tmp_path / "external.lock"
    external_lock.touch()
    os.link(external_lock, store._path(second).with_suffix(".lock"))
    with pytest.raises(ValueError):
        store.archive(second)
    assert external_lock.read_bytes() == b""


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 按句柄删除")
def test_purge_reports_disposition_failure_and_can_retry(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    first, second = finished(store), finished(store)
    for session_id in (first, second):
        age(store._path(session_id), 40)
        store.archive(session_id)
    failing = store.root / "archive" / f"{second}.jsonl"
    before = failing.read_bytes()
    open_for_purge = session.open_for_archive_purge

    def fail():
        raise PermissionError("injected disposition failure")

    @contextmanager
    def fail_one(path):
        with open_for_purge(path) as (file, mark_for_deletion):
            yield file, fail if path == failing else mark_for_deletion

    args = ["prune", "--older-than", "30", "--purge", "--sessions-dir", str(store.root)]
    with monkeypatch.context() as patch:
        patch.setattr(session, "open_for_archive_purge", fail_one)
        result = runner.invoke(app, args)
    assert result.exit_code == 1, result.output
    assert store.list_archived() == [second]
    assert failing.read_bytes() == before
    assert runner.invoke(app, args).exit_code == 0
    assert store.list_archived() == []


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 按句柄删除")
def test_purge_skips_unconfirmed_handle_identity(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    session_id = finished(store)
    age(store._path(session_id), 40)
    store.archive(session_id)
    archived = store.root / "archive" / f"{session_id}.jsonl"
    identical = tmp_path / "same-bytes.jsonl"
    data = archived.read_bytes()
    identical.write_bytes(data)
    age(identical, 40)

    @contextmanager
    def open_other_file(path):
        assert path == archived
        with identical.open("rb") as file:
            yield file, lambda: pytest.fail("未经身份确认的对象不得删除")

    monkeypatch.setattr(session, "open_for_archive_purge", open_other_file)
    result = runner.invoke(app, ["prune", "--older-than", "30", "--purge",
                                 "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, result.output
    assert "无法确认归档文件身份" in result.output and "跳过 1" in result.output
    assert archived.read_bytes() == identical.read_bytes() == data


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 按句柄删除")
def test_purge_replays_pending_log_from_its_handle_and_keeps_it(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = pending(store)
    archive = store.root / "archive"
    archive.mkdir()
    path = archive / f"{session_id}.jsonl"
    store._path(session_id).rename(path)
    data = path.read_bytes()
    with pytest.raises(ValueError, match="存在未决工具结果"):
        store.purge(session_id)
    assert path.read_bytes() == data


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 按句柄删除")
def test_purge_skips_unavailable_handle_and_retries_after_release(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = finished(store)
    store.archive(session_id)
    archived = store.root / "archive" / f"{session_id}.jsonl"
    before = archived.read_bytes()
    with archived.open("rb") as reader:
        assert store.purge(session_id) is False
        assert reader.read() == before
    assert store.purge(session_id) is True
    assert not archived.exists()


def test_archives_and_restores_v1_session(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    session_id = store.new_session("旧格式")
    path = store.root / f"{session_id}.jsonl"
    header = json.loads(path.read_text(encoding="utf-8"))
    header["version"] = 1
    path.write_text(json.dumps(header, ensure_ascii=False) + "\n", encoding="utf-8")
    state = AgentState(
        messages=[{"role": "user", "content": "旧格式"},
                  {"role": "assistant", "content": "完成"}],
        step=1, finished=True, stop_reason="done", session_id=session_id,
    )
    with path.open("ab") as file:
        file.write((json.dumps({"state": asdict(state)}, ensure_ascii=False) + "\n").encode("utf-8"))
    age(path, 40)

    plan = store.retention_plan(30, now=NOW)
    assert [entry["session_id"] for entry in plan["entries"]] == [session_id]
    assert store.archive(session_id) is True
    assert store.restore(session_id) is True
    assert store.load(session_id) == state


def test_memory_session_describe_still_uses_in_memory_state(tmp_path):
    store = MemorySessionStore(tmp_path / "sessions")
    session_id = store.new_session("临时")
    entry = store.describe(session_id)
    assert entry["session_id"] == session_id and entry["name"] == "临时"
    assert [item["session_id"] for item in store.summaries()] == [session_id]


@pytest.mark.parametrize("args", [
    ["prune", "--older-than", "-1"],
    ["prune", "--older-than", "inf"],
    ["prune", "--older-than", "1e308"],
    ["prune", "--older-than", "30", "--limit", "0"],
    ["restore", "../escape"],
])
def test_retention_commands_reject_invalid_input(tmp_path, args):
    result = runner.invoke(app, [*args, "--sessions-dir", str(tmp_path / "sessions")])
    assert result.exit_code == 2, result.output
    assert "Traceback" not in result.output
