import asyncio
from contextlib import contextmanager
from dataclasses import replace
import json
import multiprocessing
from pathlib import Path
import re
from threading import Event
from unittest.mock import patch

import pytest

from coding_agent.plugins.memory import project as memory
from coding_agent.plugins.memory import commands as cli
from coding_agent.core.session import SessionStore
from coding_agent.harness.builder import AgentBuilder
from coding_agent.plugin_runtime import storage
from tests.coding_agent.test_delegation import configuration


def grants(*paths):
    (Path.home() / ".coding-agent/settings.json").write_text(
        json.dumps({"memoryProjects": {str(path): True for path in paths}}))


def session(config, task="project A"):
    store = SessionStore(config.session_dir)
    sid = store.new_session(task, workspace=config.workspace)
    return dict(config=config, store=store, session_id=sid, temporary=False, state={})


@pytest.fixture
def args(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".coding-agent").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    a = tmp_path / "A"
    (a / ".git").mkdir(parents=True)
    grants(a)
    return session(replace(configuration(a), enabled_plugins=("builtin.memory",)))


def seed(args, value):
    storage.builtin_value(args["config"], memory.ID, "project", "notes", value=value)
    return next((Path.home() / ".coding-agent/storage/builtin.memory").glob("*.json"))


def confirm(preview):
    return re.search(r"confirm [0-9a-f]{8}", preview)[0]


async def request(args, text):
    return confirm(await cli.manage("propose " + text, **args))


async def save(args, text):
    await cli.manage(await request(args, text), **args)
    return memory.load(args["config"])


async def test_help_without_session_or_authorization():
    state = {"sentinel": True}
    assert "/memory propose" in await cli.manage(" ", config=None, store=None, session_id=None,
                                               temporary=True, state=state)
    assert state == {"sentinel": True}
    assert not await cli.after_turn("以后用 uv", config=None, store=None, session_id=None,
                                   temporary=False, state=state)


async def test_migrate_on_first_confirmation_and_merge(args):
    config = args["config"]
    path = seed(args, ["测试用 pytest", "docs"])
    before = path.read_bytes()
    notes = memory.load(config)
    first = notes.entries[0]
    assert [n.text for n in notes.entries] == ["测试用 pytest", "docs"]
    assert first.id in await cli.manage("list", **args)
    assert first.text in await cli.manage("recall PYTEST", **args)
    assert "已有相同" in await cli.manage("propose   docs  ", **args)
    command = await request(args, "测试用 uv run pytest")
    await cli.manage("reject", **args)
    with pytest.raises(ValueError):
        await cli.manage(command, **args)
    assert path.read_bytes() == before
    preview = await cli.manage("propose 测试用 uv run pytest", **args)
    assert all(part in preview for part in [first.text, first.id, "uv run pytest", "第 1 轮", "版本 0", "keep"])
    with pytest.raises(ValueError, match="明确选择"):
        await cli.manage(confirm(preview), **args)
    assert path.read_bytes() == before
    await cli.manage(await request(args, "测试用 uv run pytest") + " keep", **args)
    new = memory.load(config)
    assert new.entries[:2] == notes.entries and new.revision == 1
    assert new.entries[-1].session_id == args["session_id"] and new.entries[-1].turn == 1
    with pytest.raises(ValueError):
        await cli.manage(command, **args)
    preview = await cli.manage(f"replace {first.id} 测试改用 make", **args)
    assert first.text in preview
    await cli.manage(confirm(preview), **args)
    updated = memory.load(config)
    assert updated.entries[-1].id == first.id and updated.revision == 2
    assert first.text not in json.dumps(json.loads(path.read_bytes()), ensure_ascii=False)
    for text in ("测试改用 MAKE", "测试改用"):
        assert "已不存在" in await cli.manage("forget " + text, **args)
    command = confirm(await cli.manage("forget-id " + first.id, **args))
    await cli.manage(command, **args)
    assert "已不存在" in await cli.manage("forget-id " + first.id, **args)
    assert memory.load(config).revision == 3
    assert "测试改用 make" not in await cli.manage("list", **session(config))
    assert memory.retrieve(config, "测试") == ["测试用 uv run pytest"]


async def test_racing_confirmations_and_content_change(args):
    config = args["config"]
    other = session(config)
    left, right = await asyncio.gather(request(args, "left"), request(other, "right"))
    results = await asyncio.gather(cli.manage(left, **args), cli.manage(right, **other), return_exceptions=True)
    assert sum(isinstance(item, str) and "已保存" in item for item in results) == 1
    assert sum(isinstance(item, ValueError) and "版本冲突" in str(item) for item in results) == 1
    notes = memory.load(config)
    assert notes.revision == 1 and len(notes.entries) == 1
    original = notes.entries[0]
    preview = await cli.manage(f"replace {original.id} replacement", **args)
    outside = notes.encode()
    outside["entries"][0]["text"] = "manually changed"
    seed(args, outside)
    with pytest.raises(ValueError, match="版本冲突.*manually changed"):
        await cli.manage(confirm(preview), **args)
    assert memory.retrieve(config) == ["manually changed"]
    assert not args["state"]


async def test_forget_invalidates_preview_and_request(args):
    config = args["config"]
    await save(args, "marker")
    pending = await request(args, "marker revised")
    other = session(config)
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        preview = caps.preview
        assert preview.text.count("marker") == 1 and memory.prompt_current(config, preview)
        await cli.manage(confirm(await cli.manage("forget marker", **other)), **other)
        assert not memory.prompt_current(config, preview)
        assert (await caps.registry.get("memory").execute(action="search")).content == "[]"
    with pytest.raises(ValueError, match="已不存在") as exc:
        await cli.manage(pending + " keep", **args)
    assert "marker" not in str(exc.value) and not args["state"]
    async with agent.turn([]) as caps:
        assert "marker" not in caps.prompt[0]


@pytest.mark.parametrize("mode", ["expire", "session", "project", "temporary", "disabled", "revoke",
                                   "restore", "workspace-write", "read-only", "tools", "plan", "stop"])
async def test_confirmation_binding(args, mode, tmp_path, monkeypatch):
    config = args["config"]
    command = await request(args, "safe note")
    if mode == "expire":
        monkeypatch.setattr(cli, "monotonic", lambda: float("inf"))
    elif mode == "session":
        args["session_id"] = session(config)["session_id"]
    elif mode == "project":
        b = tmp_path / "B"
        b.mkdir()
        grants(config.workspace, b)
        args = dict(session(config.for_workspace(b)), state=args["state"])
    elif mode == "temporary":
        args["temporary"] = True
    elif mode == "disabled":
        args["config"] = replace(config, disabled_plugins=(memory.ID,))
    elif mode in ("revoke", "restore"):
        grants()
        if mode == "restore":
            grants(config.workspace)
    elif mode == "tools":
        args["config"] = replace(config, allowed_tools=("read",))
    elif mode == "plan":
        args["config"] = replace(config, plan_mode=True)
    elif mode == "stop":
        (Path.home() / ".coding-agent/STOP").touch()
    else:
        args["config"] = replace(config, permissions=mode)
    with pytest.raises(ValueError):
        await cli.manage(command, **args)
    assert not args["state"]
    assert not list((Path.home() / ".coding-agent/storage").rglob("*.json"))


@pytest.mark.parametrize("mode", ["error", "cancel", "revoke", "clear"])
async def test_staged_write_failure(args, mode, monkeypatch):
    path = seed(args, ["old note"])
    before = path.read_bytes()
    command = await request(args, "new")
    reached, release = Event(), Event()
    original = storage.staged_write

    @contextmanager
    def intercept(target, data):
        with original(target, data) as tmp:
            reached.set()
            if mode == "error":
                raise OSError("private-path")
            if mode == "revoke":
                grants()
            if mode in ("cancel", "clear"):
                assert release.wait(5)
            yield tmp

    with monkeypatch.context() as patch:
        patch.setattr(storage, "staged_write", intercept)
        task = asyncio.create_task(cli.manage(command, **args))
        assert await asyncio.to_thread(reached.wait, 5)
        if mode == "cancel":
            task.cancel()
        if mode == "clear":
            args["state"].clear()
        release.set()
        with pytest.raises(asyncio.CancelledError if mode == "cancel" else ValueError) as error:
            await task
        assert "private-path" not in str(error.value)
    assert not args["state"] and path.read_bytes() == before
    assert {p.suffix for p in path.parent.iterdir()} == {".json", ".lock"}
    grants(args["config"].workspace)
    assert (await save(args, "new")).revision == 1


def _writer(home, config, text, ready, results):
    async def run():
        local = session(config)
        command = await request(local, text)
        ready.wait(timeout=10)
        try:
            await cli.manage(command, **local)
        except ValueError as exc:
            results.put("冲突" if "版本冲突" in str(exc) else "其他失败")
        else:
            results.put("成功")

    with patch.object(Path, "home", return_value=home):
        asyncio.run(run())


def test_two_processes_same_revision(args):
    config = args["config"]
    context = multiprocessing.get_context("spawn")
    ready, results = context.Barrier(2), context.Queue()
    workers = [context.Process(target=_writer, args=(Path.home(), config, text, ready, results))
               for text in ("left", "right")]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(20)
            assert worker.exitcode == 0
        assert {results.get(timeout=2), results.get(timeout=2)} == {"成功", "冲突"}
        assert memory.load(config).revision == 1
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join()
        results.close()


@pytest.mark.parametrize("raw", [
    b"invalid-json-private", b"[1]", b"null", b'[""]', b"[" * 2000 + b"]" * 2000,
    b" " * (256 * 1024 + 1), b'["sk-synthetic"]',
    b'{"schema_version":2,"revision":1,"entries":[]}',
    b'{"schema_version":1,"revision":true,"entries":[]}',
    b'{"schema_version":1,"revision":1,"revision":2,"entries":[]}',
    b'{"schema_version":1,"revision":1,"entries":[{"id":"bad","text":"abc","updated_at":1}]}',
    json.dumps([str(i) for i in range(33)]).encode(), json.dumps(["a" * 501]).encode(),
], ids=["broken", "item", "null", "empty", "deep", "large", "secret", "schema", "bool", "duplicate",
        "id", "many", "long"])
async def test_invalid_storage_untouched(args, raw):
    command = await request(args, "new")
    path = seed(args, [])
    path.write_bytes(raw)
    for action in (command, "list", "propose valid"):
        with pytest.raises(ValueError) as error:
            await cli.manage(action, **args)
        assert "private" not in str(error.value) and "synthetic" not in str(error.value)
        assert path.read_bytes() == raw
    assert not args["state"]


async def test_capacity_and_credentials(args):
    config = args["config"]
    for text in ("unused", "sk-synthetic", "x" * 501, "password=secret", "a\x1b", " "):
        with pytest.raises(ValueError) as error:
            await cli.manage("propose " + text, **args)
        assert not args["state"]
        if text.strip():
            assert text not in str(error.value)
    path = seed(args, [f"n-{i}" for i in range(32)])
    before = path.read_bytes()
    with pytest.raises(ValueError, match="已满"):
        await request(args, "completely different")
    assert path.read_bytes() == before
    note = memory.load(config).entries[0]
    preview = await cli.manage(f"replace {note.id} " + "a" * 500, **args)
    await cli.manage(confirm(preview), **args)
    assert len(memory.retrieve(config)) == 32
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "n-31" in caps.prompt[0] and "n-27" not in caps.prompt[0]


@pytest.mark.parametrize("link", ["file", "lock"])
async def test_storage_redirect(args, link, tmp_path):
    path = seed(args, ["old"])
    command = await request(args, "new")
    target = tmp_path / "unrelated"
    target.touch()
    if link == "lock":
        path = path.with_suffix(".lock")
    else:
        path.unlink()
    path.symlink_to(target)
    with pytest.raises(ValueError):
        await cli.manage(command, **args)
    assert target.read_bytes() == b""


def append(args, raw=None, *, done=True):
    store, sid = args["store"], args["session_id"]
    with store.claim(sid):
        active = store.load(sid)
        if raw:
            active = active.next_turn(raw)
            store.append_step(sid, active)
        if done:
            active.messages.append({"role": "assistant", "content": "以后仅保存助手输出"})
            active.finished, active.stop_reason = True, "done"
            store.append_step(sid, active)


async def test_auto_uses_only_new_finished_user_material(args):
    config = args["config"]
    append(args)
    await cli.manage("auto on", **args)
    assert not await cli.after_turn("project A", **args)
    append(args, "以后仅使用原文")
    assert not await cli.after_turn("以后仅保存助手输出", **args)
    for title in ("临时测试", "以后用 sk-synthetic", "以后统一用 <tool>结果</tool>"):
        append(args, title)
        assert not await cli.after_turn(title, **args)
    raw = "以后统一使用 uv 跑测试"
    append(args, raw, done=False)
    assert not await cli.after_turn(raw, **args)
    append(args)
    preview = await cli.after_turn(raw, **args)
    assert raw in preview and "第 6 轮" in preview
    assert not memory.retrieve(config)
    await cli.manage(confirm(preview), **args)
    assert memory.retrieve(config) == [raw]
    assert not await cli.after_turn(raw, **args)
    await cli.manage("auto off", **args)
    assert not args["state"]
    append(args, "以后使用 make")
    assert not await cli.after_turn("以后使用 make", **args)


async def test_delegation_and_user_scope_denied(args):
    config, store = args["config"], args["store"]
    child = store.new_session("child", delegated_from=args["session_id"], workspace=config.workspace)
    scoped = store.new_session("只能在项目内写入", workspace=config.workspace)
    for sid in (child, scoped):
        with pytest.raises(ValueError, match="不允许"):
            await cli.manage("propose demo", **dict(args, session_id=sid))
        assert not args["state"]


async def test_credential_rotation_before_commit(args, monkeypatch):
    command = await request(args, "new-credential")
    changed = replace(args["config"], api_key="new-credential")

    def unexpected_stage(*_):
        pytest.fail("疑似凭据不应写入临时文件")

    monkeypatch.setattr(storage, "staged_write", unexpected_stage)
    with pytest.raises(ValueError, match="凭据") as exc:
        await cli.manage(command, **dict(args, config=changed))
    assert "new-credential" not in str(exc.value)
    assert not args["state"] and not memory.retrieve(changed)


async def test_sdk_grant_withdrawal_and_model_cannot_confirm(args):
    grants()
    config = replace(args["config"], plugin_grants={"builtin:builtin.memory": ("tools", "storage", "prompts")})
    args["config"] = config
    command = await request(args, "review with humans")
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        execute = caps.registry.get("memory").execute
        assert not (await execute(action="confirm", text=command)).ok
        assert (await execute(action="search")).content == "[]"
        config.plugin_grants.clear()
        assert not (await execute(action="search")).ok
    with pytest.raises(ValueError):
        await cli.manage(command, **args)
    assert not args["state"]


async def test_idle_expiry_removes_body(args, monkeypatch):
    monkeypatch.setattr(cli, "TTL", 0.01)
    await request(args, "private candidate")
    await asyncio.sleep(0.05)
    assert not args["state"] and not memory.retrieve(args["config"])


async def test_prompt_budget_skips_whole_notes(args):
    config = replace(args["config"], context_token_budget=12000, context_safety_margin=4000)
    seed(args, ["short", "很" * 500])
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        assert "short" in caps.prompt[0] and "很" not in caps.prompt[0]
    assert "很" * 500 in await cli.manage("list", **args)
