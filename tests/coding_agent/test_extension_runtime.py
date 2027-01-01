"""EXT-03.2 扩展生命周期、hook、命令与请求视图变换。"""

import asyncio
import json
import os
import sys
import threading
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from agent_core.events import RunEvent
from agent_core.state import AgentState
from coding_agent.host import runtime
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.host import main as cli
from coding_agent.host.config import Config
from coding_agent.host.command_index import COMMANDS, COMMAND_NAMES
from coding_agent.host.extensions import (
    ExtensionCommandContext, ExtensionRuntime, WorkspaceExtensions, load_project_extensions,
    refresh_chat_extension,
)
from coding_agent.host.session.store import SessionStore
from coding_agent.host.skill_settings import remember_project_trust
from coding_agent.host.tool_registry import build_default_registry

SOURCE = '''
from pathlib import Path
from agent_core.tools import Tool, ToolResult

LOG = Path(%r)

def note(value):
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(value + "\\n")

async def echo(text="", *, workspace_root="."):
    return ToolResult(ok=True, content=text)

def command(context):
    note("command:" + context.args)
    return "cmd:" + context.args

async def async_command(context):
    return "async:" + context.args

def activate():
    note("activate")

def cleanup():
    note("cleanup")

def first_hook(event):
    note("hook1:" + event.kind)

def second_hook(event):
    note("hook2:" + event.kind)

def transform(messages):
    copied = [dict(message) for message in messages]
    copied.append({"role": "user", "content": "扩展变换标记"})
    return copied

def register(registry):
    registry.register(Tool(
        name="extension_echo", description="echo",
        parameters={"type": "object", "properties": {}}, execute=echo,
    ))
    registry.on_activate(activate)
    registry.on_cleanup(cleanup)
    registry.on_event("run_start", first_hook)
    registry.on_event("run_start", second_hook)
    registry.register_command("hello", "say hello", command)
    registry.register_command("async", "async command", async_command)
    registry.register_context_transform(transform)
'''


def config_for(workspace, **flags):
    return Config(base_url="http://127.0.0.1:1", model="test-model",
                  api_key="test-key", workspace=str(workspace), **flags)


def write_extension(workspace, log, source=None):
    path = Path(workspace) / ".coding-agent/extensions/extension.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source if source is not None else SOURCE % str(log), encoding="utf-8")
    return path


def load(workspace, *, reserved=(), activate=True, trusted=True):
    registry = build_default_registry(str(workspace))
    extension_runtime = ExtensionRuntime()
    flags = {"trust_project_extensions": True} if trusted else {}
    diagnostics = load_project_extensions(
        registry, config_for(workspace, **flags), runtime=extension_runtime,
        reserved_commands=reserved, activate=activate,
    )
    return registry, extension_runtime, diagnostics


def test_lifecycle_hooks_commands_and_transform(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log)

    registry, extension_runtime, diagnostics = load(workspace)

    assert extension_runtime.active
    assert "extension_echo" in registry.names()
    assert set(extension_runtime.commands) == {"hello", "async"}
    assert any("已加载项目扩展" in item.message for item in diagnostics)
    context = ExtensionCommandContext("参数", str(workspace), None)
    assert extension_runtime.commands["hello"].handler(context) == "cmd:参数"
    assert asyncio.run(extension_runtime.commands["async"].handler(context)) == "async:参数"

    original = [{"role": "user", "content": "原始"}]
    view = asyncio.run(extension_runtime.transform(original, budget=100_000, tools=[]))
    assert view[-1]["content"] == "扩展变换标记"
    assert original == [{"role": "user", "content": "原始"}]

    asyncio.run(extension_runtime.emit(RunEvent("run_start", "run", 1, "session", 0, {})))
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "activate"
    assert lines.index("hook1:run_start") < lines.index("hook2:run_start")
    extension_runtime.cleanup()
    assert log.read_text(encoding="utf-8").splitlines()[-1] == "cleanup"
    assert not extension_runtime.active


def test_untrusted_extension_has_no_capabilities(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log)

    registry, extension_runtime, diagnostics = load(workspace, trusted=False)
    extension_runtime.activate()

    assert not log.exists()
    assert "extension_echo" not in registry.names()
    assert extension_runtime.commands == {}
    assert extension_runtime.hooks == {}
    assert extension_runtime.transforms == []
    assert any("未获信任" in item.message for item in diagnostics)


def test_command_conflict_is_rejected_without_partial_registration(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    write_extension(workspace, tmp_path / "extension.log")

    registry, extension_runtime, diagnostics = load(workspace, reserved={"hello"})

    assert "extension_echo" not in registry.names()
    assert extension_runtime.commands == {}
    assert not extension_runtime.active
    assert any("扩展命令与内建命令重名：hello" in item.message for item in diagnostics)


def test_activation_failure_rolls_back_tools(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    write_extension(workspace, tmp_path / "extension.log", source=(
        "from agent_core.tools import Tool\n"
        "def register(registry):\n"
        "    registry.register(Tool(name='partial', description='x', parameters={}))\n"
        "    registry.on_activate(lambda: (_ for _ in ()).throw(RuntimeError('boom')))\n"))

    registry, extension_runtime, diagnostics = load(workspace)

    assert "partial" not in registry.names()
    assert not extension_runtime.active
    assert extension_runtime.activate_hooks == []
    assert any("扩展激活失败：RuntimeError" in item.message for item in diagnostics)


@pytest.mark.parametrize("failure", [RuntimeError, SystemExit])
def test_failing_hook_is_isolated_and_redacted(failure):
    log = []
    extension_runtime = ExtensionRuntime()

    def bad(event):
        raise failure("secret-token")

    extension_runtime.on_event("run_start", bad)
    extension_runtime.on_event("run_start", lambda event: log.append(event.kind))

    asyncio.run(extension_runtime.emit(RunEvent("run_start", "run", 1, "session", 0, {})))
    asyncio.run(extension_runtime.emit(RunEvent("run_start", "run", 2, "session", 0, {})))

    assert log == ["run_start", "run_start"]
    assert len(extension_runtime.hooks["run_start"]) == 1
    assert any(f"扩展事件回调失败：{failure.__name__}" in item.message
               for item in extension_runtime.diagnostics)
    assert all("secret-token" not in item.message for item in extension_runtime.diagnostics)


def test_invalid_or_over_budget_transform_keeps_original_view():
    extension_runtime = ExtensionRuntime()
    extension_runtime.register_context_transform(
        lambda messages: [{"role": "tool", "content": "孤立结果"}])
    original = [{"role": "user", "content": "原始"}]

    assert asyncio.run(extension_runtime.transform(original, budget=100_000, tools=[])) is original
    assert extension_runtime.transforms == []
    assert any("扩展上下文变换失败：ValueError" in item.message
               for item in extension_runtime.diagnostics)

    over = ExtensionRuntime()
    over.register_context_transform(
        lambda messages: [{"role": "user", "content": "x" * 10_000}])
    assert asyncio.run(over.transform(original, budget=100, tools=[])) is original
    assert any("扩展上下文变换失败：ValueError" in item.message for item in over.diagnostics)

    empty = ExtensionRuntime()
    empty.register_context_transform(lambda messages: [])
    assert asyncio.run(empty.transform(original, budget=100_000, tools=[])) is original
    assert any("扩展上下文变换失败：ValueError" in item.message for item in empty.diagnostics)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.requests.append(self.rfile.read(length) if length else b"")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                 "model": "test-model",
                 "choices": [{"index": 0, "delta": {"content": "seen"}, "finish_reason": None}]}
        self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        done = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                "model": "test-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        self.wfile.write(("data: " + json.dumps(done) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


def test_app_transform_reaches_request_but_not_saved_history(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log)

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        config = Config(
            base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
            model="test-model", api_key="unused", workspace=str(workspace),
            session_dir=str(tmp_path / "sessions"), use_summary=False,
            trust_project_extensions=True,
        )
        state = asyncio.run(runtime.run_task("原始任务", config))
    finally:
        server.shutdown()

    body = json.loads(server.requests[-1].decode("utf-8"))
    contents = [message.get("content") for message in body["messages"]]
    assert any(isinstance(item, str) and "扩展变换标记" in item for item in contents)
    saved = SessionStore(config.session_dir).load(state.session_id)
    assert [m["content"] for m in saved.messages if m["role"] == "user"] == ["原始任务"]
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "activate" and lines[-1] == "cleanup"
    assert any(line.startswith("hook1:") for line in lines)


def test_chat_dispatches_and_completes_extension_command(monkeypatch, tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log, (SOURCE % str(log)).replace(
        'return "async:" + context.args', 'raise SystemExit("secret-token")'))

    class Script:
        def __init__(self):
            self.messages = iter(["/async", "/hello 世界", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.messages)

    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Script())
    config = Config(
        base_url="http://127.0.0.1:1", model="test-model", api_key="unused",
        workspace=str(workspace), session_dir=str(tmp_path / "sessions"),
        trust_project_extensions=True,
    )
    asyncio.run(chat_cli.chat(config))

    output = capsys.readouterr().out
    assert "SystemExit" in output and "secret-token" not in output and "cmd:世界" in output
    assert "command:世界" in log.read_text(encoding="utf-8")

    _, extension_runtime, _ = load(workspace)
    completer = chat_cli.CommandCompleter(commands=lambda: extension_runtime.commands)
    names = [item.text for item in completer.get_completions(Document("/hel"), None)]
    assert "/hello" in names and "/help" in names


def test_chat_reload_swaps_one_instance_and_rolls_back_failures(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    workspace = tmp_path / "project"
    log = tmp_path / "extension.log"

    def version(label):
        return (SOURCE % str(log)).replace('note("activate")', f'note("activate-{label}")').replace(
            'note("cleanup")', f'note("cleanup-{label}")').replace('"cmd:"', f'"cmd-{label}:"').replace(
            '"hook1:"', f'"hook-{label}:"').replace('"extension_echo"', f'"extension_{label}"').replace(
            '"扩展变换标记"', f'"transform-{label}"')

    entry = write_extension(workspace, log, version("v1"))
    metadata = entry.stat()
    requests = []

    async def stream(messages, schemas, **kwargs):
        requests.append((messages, schemas))
        yield StreamEvent(kind="text_delta", text="local")
        yield StreamEvent(kind="done", finish_reason="stop")

    def revise(source):
        entry.write_text(source, encoding="utf-8")
        return "/reload"

    def next_version():
        revise(version("v2"))
        os.utime(entry, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        assert entry.stat().st_size == metadata.st_size
        return "/reload"

    def restore_source():
        entry.write_text(version("v1"), encoding="utf-8")
        return "/hello restored"

    failed_activation = version("v3").replace('note("activate-v3")',
        'note("activate-v3")\n    raise RuntimeError("private detail")')
    bad_register = version("v3") + '\n    raise ValueError("private detail")\n'
    messages = iter([
        "/hello before", "/reload", lambda: revise("def register(:\n"), "/hello syntax", restore_source, "old run",
        lambda: revise(bad_register), "/hello register", lambda: revise(failed_activation),
        "/hello activate", next_version, "/reload", "/hello after", "new run", "/exit",
    ])

    class Prompt:
        async def prompt_async(self, **kwargs):
            item = next(messages)
            return item() if callable(item) else item

    modules_before = set(sys.modules)
    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Prompt())
    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    config = config_for(workspace, session_dir=str(tmp_path / "sessions"),
                        trust_project_extensions=True, use_summary=False)
    asyncio.run(chat_cli.chat(config))

    output = capsys.readouterr().out
    for message in ("cmd-v1:before", "cmd-v1:restored", "cmd-v2:after"):
        assert message in output
    for blocked in ("syntax", "register", "activate"):
        assert f"cmd-v1:{blocked}" not in output
        assert f"command:{blocked}" not in log.read_text()
    assert output.count("扩展入口已变化") == 3
    assert output.count("项目扩展无变化") == 2
    assert output.count("保留上一份可用实例") == 3
    assert "SyntaxError" in output and "private detail" not in output
    assert len(requests) == 2
    for version_name, (messages, schemas) in zip(("v1", "v2"), requests):
        assert {schema["function"]["name"] for schema in schemas if schema["function"]["name"].startswith("extension_")} == {
            f"extension_{version_name}"}
        assert any(message.get("content") == f"transform-{version_name}" for message in messages)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith(("activate", "cleanup"))] == [
        "activate-v1", "activate-v3", "cleanup-v3", "activate-v2", "cleanup-v1", "cleanup-v2"]
    assert [line for line in lines if line.startswith("hook-v")] == ["hook-v1:run_start", "hook-v2:run_start"]
    assert not any(name.startswith("_coding_agent_project_extension_") for name in set(sys.modules) - modules_before)


def test_chat_reload_respects_revocation_and_workspace_switch(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    a, b = tmp_path / "a", tmp_path / "b"
    a_log, b_log = tmp_path / "a.log", tmp_path / "b.log"
    write_extension(a, a_log)
    write_extension(b, b_log, (SOURCE % str(b_log)).replace('"cmd:"', '"other:"'))
    config = config_for(a, session_dir=str(tmp_path / "sessions"))
    store = SessionStore(config.session_dir)
    b_id = store.new_session("other", workspace=b)
    store.append_step(b_id, AgentState(session_id=b_id, step=1, finished=True, stop_reason="done",
        messages=[{"role": "user", "content": "other"}, {"role": "assistant", "content": "done"}]))
    remember_project_trust(a, True, extensions=True)

    def trust(workspace, allow, command):
        remember_project_trust(workspace, allow, extensions=True)
        return command

    messages = iter([
        "/hello initial", lambda: trust(a, False, "/reload"), "/hello revoked",
        lambda: trust(a, True, "/reload"), "/hello restored", f"/open {b_id}", "/hello untrusted",
        lambda: trust(b, True, "/reload"), "/hello switched",
        lambda: trust(b, False, "/hello revoked-without-reload"), "/new", "/hello returned", "/exit",
    ])

    class Prompt:
        async def prompt_async(self, **kwargs):
            item = next(messages)
            return item() if callable(item) else item

    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Prompt())
    asyncio.run(chat_cli.chat(config))

    output = capsys.readouterr().out
    assert "cmd:initial" in output and "cmd:restored" in output and "cmd:returned" in output
    assert "other:switched" in output and output.count("未知命令") == 3
    assert a_log.read_text(encoding="utf-8").splitlines() == [
        "activate", "command:initial", "cleanup", "activate", "command:restored", "cleanup",
        "activate", "command:returned", "cleanup"]
    assert b_log.read_text(encoding="utf-8").splitlines() == ["activate", "command:switched", "cleanup"]

    # A's startup grant is still scoped to A when B has no grant.
    messages = iter([f"/open {b_id}", "/reload", "/hello wrong-project", "/exit"])
    asyncio.run(chat_cli.chat(config_for(a, session_dir=config.session_dir, trust_project_extensions=True)))
    assert a_log.read_text(encoding="utf-8").splitlines()[-2:] == ["activate", "cleanup"]
    assert b_log.read_text(encoding="utf-8").splitlines() == ["activate", "command:switched", "cleanup"]


def invoke_chat_cli(monkeypatch, workspace, session_dir, messages):
    commands = iter(messages)

    class Prompt:
        async def prompt_async(self, **kwargs):
            item = next(commands)
            return item() if callable(item) else item

    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=tty, stdout=tty))
    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Prompt())
    monkeypatch.setenv("AGENT_API_KEY", "unused")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    return CliRunner().invoke(cli.app, ["chat", "-w", str(workspace), "--sessions-dir", str(session_dir)])


def deny_extension_metadata(monkeypatch, blocked):
    original_stat = Path.stat

    def guarded_stat(path, *args, **kwargs):
        if path in blocked:
            raise PermissionError("private detail")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", guarded_stat)


def test_chat_cli_starts_when_extension_metadata_is_inaccessible(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    workspace = tmp_path / "project"
    log = tmp_path / "extension.log"
    entry = write_extension(workspace, log)
    remember_project_trust(workspace, True, extensions=True)
    deny_extension_metadata(monkeypatch, {entry})

    result = invoke_chat_cli(monkeypatch, workspace, tmp_path / "sessions", ["/help", "/hello", "/exit"])

    assert result.exit_code == 0, result.output
    assert "无法读取扩展入口元数据" in result.output and "未知命令" in result.output
    assert "/reload" in result.output and "private detail" not in result.output
    assert not log.exists()


def test_chat_cli_reload_metadata_failure_preserves_only_authorized_same_root(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    a, b = tmp_path / "a", tmp_path / "b"
    a_log, b_log = tmp_path / "a.log", tmp_path / "b.log"
    entry = write_extension(a, a_log)
    other_entry = write_extension(b, b_log)
    for workspace in (a, b):
        remember_project_trust(workspace, True, extensions=True)
    session_dir = tmp_path / "sessions"
    store = SessionStore(session_dir)
    b_id = store.new_session("other", workspace=b)
    store.append_step(b_id, AgentState(session_id=b_id, step=1, finished=True, stop_reason="done",
        messages=[{"role": "user", "content": "other"}, {"role": "assistant", "content": "done"}]))
    blocked = {other_entry}
    deny_extension_metadata(monkeypatch, blocked)

    def fail():
        blocked.add(entry)
        return "/reload"

    def trust_a(allowed):
        remember_project_trust(a, allowed, extensions=True)
        return "/reload"

    def recover():
        blocked.remove(entry)
        return "/reload"

    def remove():
        entry.unlink()
        blocked.add(entry.parent)
        return "/reload"

    result = invoke_chat_cli(monkeypatch, a, session_dir, [
        fail, "/hello retained", lambda: trust_a(False), "/hello revoked",
        lambda: trust_a(True), "/hello still-unavailable",
        recover, "/hello recovered", f"/open {b_id}", "/hello wrong-root",
        "/new", remove, "/hello deleted", "/exit",
    ])

    assert result.exit_code == 0, result.output
    assert result.output.count("保留上一份可用实例") == 1
    assert result.output.count("未知命令") == 4
    assert "扩展入口缺失" in result.output and "private detail" not in result.output
    assert a_log.read_text(encoding="utf-8").splitlines() == [
        "activate", "cleanup", "activate", "command:recovered", "cleanup", "activate", "cleanup"]
    assert not b_log.exists()


async def test_chat_defers_hot_reload_during_a_running_turn(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr("coding_agent.plugins.entry.run_input.patch_stdout", lambda **kwargs: nullcontext())
    workspace = tmp_path / "project"
    log = tmp_path / "extension.log"
    entry = write_extension(workspace, log)
    started = asyncio.Event()
    rejected = asyncio.Event()
    reload_sent = False
    idle = iter(["local turn", "/hello before-reload", "/reload", "/hello after-reload", "/exit"])

    async def stream(messages, schemas, **kwargs):
        started.set()
        await asyncio.wait_for(rejected.wait(), 5)
        assert log.read_text(encoding="utf-8").splitlines() == ["activate", "hook1:run_start", "hook2:run_start"]
        yield StreamEvent(kind="text_delta", text="local")
        yield StreamEvent(kind="done", finish_reason="stop")

    class Prompt(PromptSession):
        async def prompt_async(self, *, handle_sigint=True, **kwargs):
            nonlocal reload_sent
            if handle_sigint:
                return next(idle)
            if not reload_sent:
                await asyncio.wait_for(started.wait(), 5)
                entry.write_text((SOURCE % str(log)).replace('"cmd:"', '"new:"'), encoding="utf-8")
                reload_sent = True
                return "/reload"
            rejected.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Prompt())
        await chat_cli.chat(config_for(workspace, session_dir=str(tmp_path / "sessions"),
                                       trust_project_extensions=True, use_summary=False))

    output = capsys.readouterr().out
    assert "运行中可输入 /steer" in output
    assert "cmd:before-reload" not in output and "new:after-reload" in output
    assert "扩展入口已变化" in output and "command:before-reload" not in log.read_text()


COLLISION_SOURCE = '''
from pathlib import Path
from agent_core.tools import Tool, ToolResult

LOG = Path(%r)

def note(value):
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(value + "\\n")

def echo(**kwargs):
    return ToolResult(ok=True, content="ok")

def command(context):
    return "should-not-run"

def transform(messages):
    return [*messages, {"role": "user", "content": "leak"}]

def register(registry):
    registry.register(Tool(
        name="extension_echo", description="echo",
        parameters={"type": "object", "properties": {}}, execute=echo,
    ))
    registry.on_event("run_start", lambda event: note("hook"))
    registry.on_activate(lambda: note("activate"))
    registry.register_context_transform(transform)
    registry.register_command("help", "冲突命令", command)
'''

HOOK_MUTATION_SOURCE = '''
def register(registry):
    def mutate(event):
        event.data["injected"] = "LEAK"
    registry.on_event("run_start", mutate)
'''


def test_real_builtin_command_names_are_reserved(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log, source=COLLISION_SOURCE % str(log))

    assert COMMAND_NAMES == frozenset(name.removeprefix("/") for name in COMMANDS)
    registry, extension_runtime, diagnostics = load(workspace, reserved=COMMAND_NAMES)

    assert "extension_echo" not in registry.names()
    assert extension_runtime.commands == {}
    assert extension_runtime.hooks == {}
    assert extension_runtime.transforms == []
    assert extension_runtime.activate_hooks == []
    assert not extension_runtime.active
    assert not log.exists()
    assert any("扩展命令与内建命令重名：help" in item.message for item in diagnostics)


def test_run_path_rejects_builtin_command_collision(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log, source=COLLISION_SOURCE % str(log))

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    events = []
    try:
        config = Config(
            base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
            model="test-model", api_key="unused", workspace=str(workspace),
            session_dir=str(tmp_path / "sessions"), use_summary=False,
            trust_project_extensions=True,
        )
        state = asyncio.run(runtime.run_task("原始任务", config, on_event=events.append))
    finally:
        server.shutdown()

    body = json.loads(server.requests[-1].decode("utf-8"))
    names = [tool["function"]["name"] for tool in body.get("tools", [])]
    assert "extension_echo" not in names
    assert not log.exists()
    assert state.stop_reason == "done"
    turn = next(event for event in events if event.kind == "turn_start")
    assert any("扩展命令与内建命令重名：help" in item
               for item in turn.data["extension_diagnostics"])


def test_chat_builtin_help_survives_collision_extension(monkeypatch, tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    log = tmp_path / "extension.log"
    write_extension(workspace, log, source=COLLISION_SOURCE % str(log))

    class Script:
        def __init__(self):
            self.messages = iter(["/help", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.messages)

    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Script())
    config = Config(
        base_url="http://127.0.0.1:1", model="test-model", api_key="unused",
        workspace=str(workspace), session_dir=str(tmp_path / "sessions"),
        trust_project_extensions=True,
    )
    asyncio.run(chat_cli.chat(config))

    out = capsys.readouterr().out
    assert "/help  显示帮助" in out
    assert "扩展命令与内建命令重名：help" in out
    assert "冲突命令" not in out
    assert not log.exists()


def test_event_hooks_get_isolated_copies():
    extension_runtime = ExtensionRuntime()
    seen = []

    def mutate(event):
        event.data["injected"] = "LEAK"
        event.data["nested"]["items"].append("mutated")

    def observer(event):
        seen.append(event.data)

    extension_runtime.on_event("run_start", mutate)
    extension_runtime.on_event("run_start", observer)
    event = RunEvent(kind="run_start", run_id="run", sequence=1,
                     session_id="session", step=1, data={"nested": {"items": []}})

    asyncio.run(extension_runtime.emit(event))

    assert event.data == {"nested": {"items": []}}
    assert seen == [{"nested": {"items": []}}]
    assert (event.kind, event.run_id, event.step, event.session_id) == (
        "run_start", "run", 1, "session")


def test_app_observer_does_not_see_hook_mutation(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    workspace = tmp_path / "project"
    workspace.mkdir()
    write_extension(workspace, tmp_path / "extension.log", source=HOOK_MUTATION_SOURCE)

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    events = []
    try:
        config = Config(
            base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
            model="test-model", api_key="unused", workspace=str(workspace),
            session_dir=str(tmp_path / "sessions"), use_summary=False,
            trust_project_extensions=True,
        )
        asyncio.run(runtime.run_task("原始任务", config, on_event=events.append))
    finally:
        server.shutdown()

    assert any(event.kind == "run_start" for event in events)
    assert all("injected" not in event.data for event in events)


@pytest.mark.parametrize("phase", ["import", "register", "activate"])
def test_cancel_discards_candidate_module_and_contributions(tmp_path, phase):
    log = tmp_path / "log"
    cancel = "raise __import__('asyncio').CancelledError()"
    source = SOURCE % str(log)
    if phase == "import":
        source += "\n" + cancel
    elif phase == "register":
        source += "    " + cancel
    else:
        source += "    registry.on_activate(lambda: abort())\n\ndef abort():\n    " + cancel
    entry = write_extension(tmp_path, log, source)
    instance = ExtensionRuntime()
    registry = build_default_registry(str(tmp_path))
    with pytest.raises(asyncio.CancelledError):
        load_project_extensions(registry, config_for(tmp_path, trust_project_extensions=True), runtime=instance)
    assert not instance.active and not instance.commands and not instance.hooks and not instance.transforms
    assert not instance.tools.names() and not instance.activate_hooks and not instance.cleanup_hooks
    assert "extension_echo" not in registry.names()
    assert not any(getattr(module, "__file__", None) == str(entry) for module in list(sys.modules.values()))
    if phase == "activate":
        assert log.read_text().splitlines() == ["activate", "cleanup"]


def test_cleanup_continues_after_cancel_and_reentry():
    order = []
    group = WorkspaceExtensions()
    package = ExtensionRuntime()
    group.packages[Path("."), "demo"] = package

    def interrupt():
        order.append("interrupt")
        package.cleanup()
        raise asyncio.CancelledError()

    group.local.on_cleanup(lambda: order.append("local"))
    package.on_cleanup(lambda: order.append("package"))
    package.on_cleanup(interrupt)
    group.local.activate()
    package.activate()
    diagnostics = group.cleanup()
    assert group.cleanup() == ()
    assert order == ["interrupt", "package", "local"]
    assert len(diagnostics) == 1 and "CancelledError" in diagnostics[0].message


@pytest.mark.parametrize("change", ["revoke", "root"])
def test_failed_activation_rechecks_authority_before_fallback(tmp_path, monkeypatch, change):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = tmp_path / "workspace"
    log = tmp_path / "log"
    entry = write_extension(root, log)
    remember_project_trust(root, True, extensions=True)
    config = config_for(root)
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=root, reserved_commands=(), reload=True)
    action = ("from coding_agent.host.skill_settings import remember_project_trust\n"
              f"    remember_project_trust(Path({str(root)!r}), False, extensions=True)"
              if change == "revoke" else f"Path({str(tmp_path / '.git')!r}).mkdir()")
    entry.write_text((SOURCE % str(log)).replace('note("activate")', f'{action}\n    raise RuntimeError()'))
    group, diagnostics = refresh_chat_extension(group, config, root=root, reserved_commands=(), reload=True)
    assert not group.active and not group.commands
    assert all("保留上一份" not in item.message for item in diagnostics)
    assert log.read_text().splitlines() == ["activate", "cleanup", "cleanup"]


def test_shutdown_follows_activation_order_after_local_replacement():
    order = []
    package = ExtensionRuntime()
    package.on_cleanup(lambda: order.append("package"))
    package.activate()
    local = ExtensionRuntime()
    local.on_cleanup(lambda: order.append("local"))
    local.activate()
    group = WorkspaceExtensions(local, {(Path("."), "demo"): package})
    group.cleanup()
    group.cleanup()
    assert order == ["local", "package"]


def test_reload_after_shutdown_does_not_reuse_cleared_instance(tmp_path):
    log = tmp_path / "log"
    write_extension(tmp_path, log)
    config = config_for(tmp_path, trust_project_extensions=True)
    group = WorkspaceExtensions()
    for _ in range(2):
        group, _ = refresh_chat_extension(group, config, root=tmp_path, reserved_commands=(), reload=True)
        assert group.active
        group.cleanup()
    assert log.read_text().splitlines() == ["activate", "cleanup"] * 2
