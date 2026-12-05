"""EXT-03.2 扩展生命周期、hook、命令与请求视图变换。"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from prompt_toolkit.document import Document

from agent_core.events import RunEvent
from coding_agent import app as runtime
from coding_agent.cli import chat as chat_cli
from coding_agent.config import Config
from coding_agent.core.builtin_commands import COMMANDS, COMMAND_NAMES
from coding_agent.core.extensions import (
    ExtensionCommandContext, ExtensionRuntime, load_project_extensions,
)
from coding_agent.core.session import SessionStore
from coding_agent.core.tools import build_default_registry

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


def test_failing_hook_is_isolated_and_redacted():
    log = []
    extension_runtime = ExtensionRuntime()

    def bad(event):
        raise RuntimeError("secret-token")

    extension_runtime.on_event("run_start", bad)
    extension_runtime.on_event("run_start", lambda event: log.append(event.kind))

    asyncio.run(extension_runtime.emit(RunEvent("run_start", "run", 1, "session", 0, {})))
    asyncio.run(extension_runtime.emit(RunEvent("run_start", "run", 2, "session", 0, {})))

    assert log == ["run_start", "run_start"]
    assert len(extension_runtime.hooks["run_start"]) == 1
    assert any("扩展事件回调失败：RuntimeError" in item.message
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
    write_extension(workspace, log)

    class Script:
        def __init__(self):
            self.messages = iter(["/hello 世界", "/exit"])

        async def prompt_async(self, **kwargs):
            return next(self.messages)

    monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Script())
    config = Config(
        base_url="http://127.0.0.1:1", model="test-model", api_key="unused",
        workspace=str(workspace), session_dir=str(tmp_path / "sessions"),
        trust_project_extensions=True,
    )
    asyncio.run(chat_cli.chat(config))

    assert "cmd:世界" in capsys.readouterr().out
    assert "command:世界" in log.read_text(encoding="utf-8")

    _, extension_runtime, _ = load(workspace)
    completer = chat_cli.CommandCompleter(commands=lambda: extension_runtime.commands)
    names = [item.text for item in completer.get_completions(Document("/hel"), None)]
    assert "/hello" in names and "/help" in names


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
