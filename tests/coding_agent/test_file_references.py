import asyncio
import os
import subprocess
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as cli
from coding_agent.host import main as entrypoint
from coding_agent.plugins.entry.run_input import RunInput
from coding_agent.host.config import Config
from coding_agent.host import file_references as refs
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.host.session.input_history import display_text, parse_skill_message
from coding_agent.host.builder import AgentBuilder


def test_references_are_bounded_and_resolved_once(tmp_path, monkeypatch):
    (tmp_path / "记录 甲.txt").write_text("中文<&\n", encoding="utf-8-sig")
    (tmp_path / "README").write_text("第二段", encoding="utf-8")
    original = refs._read_file
    reads = []

    def read(policy, path, target, limit):
        reads.append(target.name)
        return original(policy, path, target, limit)

    monkeypatch.setattr(refs, "_read_file", read)
    raw = '联系 @同事 或 a@host.test，保留 @@demo.txt。\n检查 @"记录 甲.txt" @"./记录 甲.txt" @"README"'
    expanded = refs.attach_workspace_files(raw, raw, str(tmp_path))
    assert reads == ["记录 甲.txt", "README"]
    assert "中文&lt;&amp;" in expanded and "第二段" in expanded
    assert display_text(expanded, workspace_files=True) == raw
    assert display_text(expanded) == expanded
    ordinary = "普通 @ @同事 @team a@host.test @@demo.txt"
    assert refs.attach_workspace_files(ordinary, ordinary, str(tmp_path)) == ordinary


@pytest.mark.parametrize(("raw", "error"), [
    ("@missing.txt", "不存在"),
    ("@../outside.txt", "超出工作区"),
    ("@D:/outside.txt", "相对路径"),
    ("@D:outside.txt", "相对路径"),
    ("@/outside.txt", "相对路径"),
    ('@"unfinished', "完整"),
    ('@""', "非空"),
    ("@./folder", "普通文本文件"),
    ("@binary.bin", "二进制"),
    ("@invalid.bin", "UTF-8"),
    ("@big.txt", "50 KiB"),
    ("@medium.txt @other.txt", "50 KiB"),
])
def test_invalid_references_fail_the_whole_input(tmp_path, raw, error):
    (tmp_path / "folder").mkdir()
    (tmp_path / "binary.bin").write_bytes(b"foo\x00bar")
    (tmp_path / "invalid.bin").write_bytes(b"\xff")
    (tmp_path / "big.txt").write_bytes(b"x" * (refs.MAX_BYTES + 1))
    for name in ("medium.txt", "other.txt"):
        (tmp_path / name).write_bytes(b"x" * (refs.MAX_BYTES // 2))
    with pytest.raises(refs.FileReferenceError, match=error):
        refs.attach_workspace_files(raw, raw, str(tmp_path))


def test_outside_link_is_neither_read_nor_offered(tmp_path):
    work, outside = tmp_path / "work", tmp_path / "outside"
    work.mkdir()
    outside.mkdir()
    (outside / "outside.txt").write_text("synthetic", encoding="utf-8")
    link = work / "linked"
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link), str(outside)],
                       check=True, capture_output=True)
    else:
        link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(refs.FileReferenceError, match="超出工作区"):
        refs.attach_workspace_files("@linked/outside.txt", "@linked/outside.txt", str(work))
    assert list(refs.complete_workspace_files("@lin", str(work))) == []
    assert list(refs.complete_workspace_files("@linked/", str(work))) == []


def test_file_candidates_coexist_with_commands_and_skills(tmp_path):
    directory = tmp_path / "项目 目录"
    directory.mkdir()
    (directory / "笔记.txt").touch()
    running = False
    completer = cli.CommandCompleter(lambda: running, lambda: [("receipt", "归档", False)], lambda: str(tmp_path))

    def choices(text, cursor=None):
        return [item.text for item in completer.get_completions(Document(text, cursor), CompleteEvent())]

    assert choices("/mo") == ["/model"]
    assert choices("/skill:re") == ["receipt"]
    assert choices("/open @项") == []
    assert choices("人名 someone@项") == []
    assert choices("多行\n查看 @项 后文", 8) == ['@"项目 目录/']
    assert choices('查看 @"项目 目录/笔') == ['@"项目 目录/笔记.txt" ']
    assert choices('查看 @"项目 目录/笔记.txt"') == []
    assert choices("/skill:receipt @项") == ['@"项目 目录/']
    running = True
    assert choices("/") == ["/steer", "/follow", "/pending", "/subagents", "/exit"]
    assert choices("/follow @项") == ['@"项目 目录/']


@pytest.mark.parametrize("key", ["\t", "\r"])
async def test_file_menu_accepts_without_submitting(tmp_path, monkeypatch, key):
    monkeypatch.setenv("TERM", "xterm")
    (tmp_path / "项目 资料.txt").touch()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = cli.new_prompt()
        prompt.completer.workspace = lambda: str(tmp_path)
        pending = asyncio.create_task(prompt.prompt_async())
        pipe.send_text("读 @项")
        async with asyncio.timeout(5):
            while not prompt.default_buffer.complete_state:
                await asyncio.sleep(0.01)
            pipe.send_text(key)
            while prompt.default_buffer.text != '读 @"项目 资料.txt" ':
                await asyncio.sleep(0.01)
        assert not pending.done()
        pipe.send_text("\r")
        assert await asyncio.wait_for(pending, 5) == '读 @"项目 资料.txt" '


def test_chat_cli_keeps_invalid_input_and_consumes_queue_once(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    sessions = tmp_path / "sessions"
    (work / "第一份.txt").write_text("first-snapshot", encoding="utf-8")
    queued = work / "后续.txt"
    queued.write_text("before-queue", encoding="utf-8")
    for name, value in {"AGENT_API_KEY": "unused", "AGENT_MODEL": "offline-test",
                        "AGENT_BASE_URL": "http://127.0.0.1:1", "AGENT_NO_SKILLS": "true"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(entrypoint, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    inputs = RunInput()
    monkeypatch.setattr(cli, "RunInput", lambda: inputs)
    messages = iter((
        ("", "读 @缺失.txt"),
        ("读 @缺失.txt", "读 @第一份.txt"),
        ("", "/take follow"),
        ("等 @缺失.txt", "/exit"),
    ))

    class Script:
        async def prompt_async(self, default=""):
            draft, message = next(messages)
            assert default == draft
            return message

    monkeypatch.setattr(cli, "new_prompt", Script)
    requests = []

    async def stream(messages, schemas, **kwargs):
        assert all("workspace_files" not in m for m in messages)
        requests.append([m["content"] for m in messages if m["role"] == "user"])
        if len(requests) == 1:
            inputs.accept("/follow 读 @后续.txt")
            inputs.accept("/follow 等 @缺失.txt")
            queued.write_text("at-consumption", encoding="utf-8")
        yield StreamEvent("text_delta", text="完成")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    result = CliRunner().invoke(entrypoint.app, ["chat", "-w", str(work), "--sessions-dir", str(sessions)])
    assert result.exit_code == 0, result.output
    assert result.output.count("不存在；原始输入未提交") == 2
    assert len(requests) == 2
    assert requests[1][0] == requests[0][0] and "first-snapshot" in requests[0][0]
    assert "at-consumption" in requests[1][1] and "before-queue" not in requests[1][1]
    assert not inputs.followups
    store = SessionStore(sessions)
    [sid] = store.list_sessions()
    assert [p["display"] for p in store.user_history(sid)] == ["读 @第一份.txt", "读 @后续.txt"]
    assert [m["content"] for m in store.load(sid).messages if m["role"] == "user"] == requests[1]
    assert all(m["workspace_files"] is True for m in store.load(sid).messages if m["role"] == "user")


@pytest.mark.parametrize("store_type", [SessionStore, MemorySessionStore])
async def test_resume_and_fork_keep_snapshot_until_explicit_submission(tmp_path, monkeypatch, store_type):
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="offline-test",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"), no_skills=True)
    file = tmp_path / "draft.txt"
    file.write_text("original-snapshot", encoding="utf-8")
    store = store_type(config.session_dir)
    raw = "读 @draft.txt"
    initial = await app.run_task(raw, config, store=store, has_steering=lambda: True, workspace_references=True)
    file.write_text("new-snapshot", encoding="utf-8")
    request = []

    async def stream(messages, schemas, **kwargs):
        assert all("workspace_files" not in m for m in messages)
        request.extend(messages)
        yield StreamEvent("text_delta", text="完成")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    final = await app.resume_task(initial.session_id, config, store=store)
    assert final.finished and "original-snapshot" in request[1]["content"]
    assert "new-snapshot" not in request[1]["content"]
    html = store.export(initial.session_id, tmp_path / "out.html")
    assert raw in html.read_text(encoding="utf-8")
    assert "original-snapshot" not in html.read_text(encoding="utf-8")
    jsonl = store.export(initial.session_id, tmp_path / "out.jsonl")
    assert "original-snapshot" in jsonl.read_text(encoding="utf-8")
    imported = store.import_session(jsonl)
    assert store.load(imported).messages == final.messages
    assert store.user_history(imported)[0]["display"] == raw
    fork = store.fork(initial.session_id, message=1)
    assert store.draft_prompt(fork) == raw
    request.clear()
    await app.submit_turn(fork, raw, replace(config, workspace=str(tmp_path / "other")),
                          store=store, workspace_references=True)
    assert "new-snapshot" in request[1]["content"]
    assert store.draft_prompt(fork) is None
    assert store.user_history(fork)[0]["display"] == raw
    assert store.load(fork).messages[0]["workspace_files"] is True
    edited = store.export(fork, tmp_path / "edited.jsonl")
    assert store.load(store.import_session(edited)).messages == store.load(fork).messages


def test_legacy_literal_workspace_block_is_preserved(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    literal = '<workspace_files>\n<file path="sample.txt">\nOLD_LITERAL\n</file>\n</workspace_files>\n\nOLD_TAIL'
    session_id = store.new_session(literal, workspace=tmp_path)
    state = store.load(session_id)
    state.messages.append({"role": "assistant", "content": "done"})
    state.finished, state.stop_reason, state.step = True, "done", 1
    store.append_step(session_id, state)
    result = CliRunner().invoke(entrypoint.app, ["history", session_id, "--messages", "--sessions-dir", str(store.root)])
    assert result.exit_code == 0 and "OLD_LITERAL" in result.output
    assert store.user_history(session_id)[0]["display"] == literal
    assert store.message_nodes(session_id)[0]["text"] == literal
    assert store.draft_prompt(store.fork(session_id, message=1)) == literal
    html = store.export(session_id, tmp_path / "legacy.html").read_text(encoding="utf-8")
    assert "OLD_LITERAL" in html and "&lt;workspace_files&gt;" in html
    jsonl = store.export(session_id, tmp_path / "legacy.jsonl")
    imported = store.import_session(jsonl)
    assert store.load(imported).messages == state.messages
    assert store.draft_prompt(store.fork(imported, message=1)) == literal


@pytest.mark.parametrize(("mode", "summary"), [("direct", True), ("follow", True), ("follow", False)])
def test_chat_reference_preflight_counts_branch_summary(tmp_path, monkeypatch, mode, summary):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("initial", workspace=tmp_path)
    state = store.load(sid)
    for turn in (1, 2):
        state.messages.append({"role": "assistant", "content": "done"})
        state.finished, state.stop_reason, state.step = True, "done", turn
        store.append_step(sid, state)
        if turn == 1:
            state = state.next_turn("second")
            store.append_step(sid, state)
    child = store.fork(sid, turn=1, summary=summary)
    if summary:
        store.save_branch_summary(child, {"source": store.branch_info(child)["source"], "text": "S" * 5500,
                                          "error": "", "model": "synthetic", "tokens_in": 0,
                                          "tokens_out": 0, "usage_known": True})
    (tmp_path / "note.txt").write_text("F" * 4000, encoding="utf-8")
    original = store.load(child)
    stored_log = store.root / f"{child}.jsonl"
    original_log = stored_log.read_bytes()
    raw = "Read @note.txt"
    monkeypatch.chdir(tmp_path)
    for name, value in {"AGENT_API_KEY": "unused", "AGENT_MODEL": "offline-test",
                        "AGENT_BASE_URL": "http://127.0.0.1:1", "AGENT_NO_SKILLS": "true",
                        "AGENT_USE_SUMMARY": "false", "AGENT_CONTEXT_TOKEN_BUDGET": "47500",
                        "AGENT_CONTEXT_SAFETY_MARGIN": "4000"}.items():
        monkeypatch.setenv(name, value)
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(entrypoint, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    inputs = RunInput()
    monkeypatch.setattr(cli, "RunInput", lambda: inputs)
    if mode == "direct":
        prompts = iter((("", raw), (raw, "/exit")))
    elif summary:
        prompts = iter((("", "ordinary"), ("", "/take follow"), (raw, "/exit")))
    else:
        prompts = iter((("", "ordinary"), ("", "/exit")))

    class Script:
        async def prompt_async(self, default=""):
            expected, text = next(prompts)
            assert default == expected
            return text

    monkeypatch.setattr(cli, "new_prompt", Script)
    requests = []

    async def stream(messages, schemas, **kwargs):
        requests.append(messages)
        if mode == "follow" and len(requests) == 1:
            inputs.accept(f"/follow {raw}")
        yield StreamEvent("text_delta", text="完成")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    result = CliRunner().invoke(entrypoint.app, ["chat", "--session", child, "--sessions-dir", str(store.root)])
    assert result.exit_code == 0, (result.exception, result.output)
    assert ("超过上下文预算" in result.output) == summary
    assert not inputs.followups
    saved = store.load(child)
    assert saved.finished and saved.stop_reason == "done"
    if mode == "direct":
        assert not requests and saved == original and stored_log.read_bytes() == original_log
    elif summary:
        assert len(requests) == 1 and saved.step == original.step + 1
        assert "S" * 5500 in next(m["content"] for m in requests[0] if m["role"] == "user")
        assert [(m["role"], m["content"]) for m in saved.messages[len(original.messages):]] == [
            ("user", "ordinary"), ("assistant", "完成"),
        ]
    else:
        assert len(requests) == 2 and saved.step == original.step + 2
        assert "F" * 4000 in requests[-1][-1]["content"]
        assert store.user_history(child)[-1]["display"] == raw


async def test_reference_budget_errors_do_not_create_sessions(tmp_path):
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="offline-test",
                    workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"), no_skills=True,
                    context_token_budget=8001)
    (tmp_path / "readme.txt").write_text("some text", encoding="utf-8")
    store = SessionStore(config.session_dir)
    with pytest.raises(refs.FileReferenceError, match="上下文预算"):
        await app.run_task("@readme.txt", config, store=store, workspace_references=True)
    assert not store.list_sessions()
    state = await app.run_task("@readme.txt", config, store=store)
    assert state.stop_reason == "context_overflow"
    assert state.messages[0]["content"] == "@readme.txt"


async def test_explicit_skill_keeps_its_original_arguments_with_reference(tmp_path):
    skill = tmp_path / "SKILL.md"
    skill.write_text("---\nname: receipt\ndescription: useful\n---\nRead the supplied note.\n", encoding="utf-8")
    (tmp_path / "note.txt").write_text("file-snapshot", encoding="utf-8")
    config = Config(api_key="unused", base_url="http://127.0.0.1:1", model="offline-test",
                    workspace=str(tmp_path), no_skills=True, skill_paths=(str(skill),), trust_project_skills=True)
    raw = "/skill:receipt 归档 @note.txt"
    async with app._expand_user_input(raw, await AgentBuilder.build(config), workspace_references=True) as result:
        expanded, workspace_files, _ = result
    assert "file-snapshot" in expanded and "Read the supplied note." in expanded
    assert workspace_files is True
    assert parse_skill_message(expanded, workspace_files=workspace_files).arguments == "归档 @note.txt"
    assert display_text(expanded, workspace_files=workspace_files) == raw


async def test_live_chat_uses_workspace_reference(api_config, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    marker = uuid4().hex
    (work / "验收 笔记.txt").write_text(f"verification={marker}\n", encoding="utf-8")
    config = replace(api_config, workspace=str(work), use_summary=False, no_skills=True, skill_paths=(),
                     max_steps=1, model_max_retries=0)
    messages = iter(('不要调用工具。读取已附上的 @"验收 笔记.txt" 正文，只原样回复 verification 等号后的值。', "/exit"))

    class Script:
        async def prompt_async(self, default=""):
            assert default == ""
            return next(messages)

    monkeypatch.chdir(work)
    monkeypatch.setattr(cli, "new_prompt", Script)
    async with asyncio.timeout(60):
        await cli.chat(config)
    store = SessionStore(config.session_dir)
    [sid] = store.list_sessions()
    state = store.load(sid)
    assert state.finished and state.step == 1, state.stop_reason
    assert not any(m.get("tool_calls") or m["role"] == "tool" for m in state.messages)
    assert state.messages[-1]["content"].strip() == marker
