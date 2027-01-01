"""本地持久 RPC 的协议与真实进程回环测试。

- 进程内：直接驱动 ``RpcServer``，用受控的假模型流验证请求/响应配对、
  事件推送、忙碌、停止、订阅、非法输入、EOF 与持久会话续接。
- 真实进程：启动实际 CLI 入口，经 stdin/stdout 回环，配合本地假 SSE 模型，
  验证严格 JSONL 边界、工具与事件配对、正常停止与退出。
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from queue import Empty, Queue

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as runtime
from coding_agent.cli.rpc import RpcServer, _Writer
from coding_agent.plugins.entry.rpc import rpc_tcp
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore

SRC = Path(__file__).resolve().parents[2] / "src"
RPC_TOKEN = "synthetic_rpc_token_for_tests_0123456789"


# --------------------------------------------------------------------------- #
# 进程内测试
# --------------------------------------------------------------------------- #

@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    monkeypatch.setenv("AGENT_API_KEY", "synthetic-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return tmp_path


def make_server(tmp_path) -> tuple[RpcServer, "io.BytesIO"]:
    import io

    out = io.BytesIO()
    config = Config.from_env(workspace=str(tmp_path))
    server = RpcServer(config, stdin=None, stdout=out)
    server._writer = _Writer(out)
    return server, out


def records(out) -> list[dict]:
    text = out.getvalue().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def text_stream(text: str):
    async def stream(*args, **kwargs):
        yield StreamEvent("text_delta", text=text)
        yield StreamEvent("done", finish_reason="stop")
    return stream


async def test_submit_response_pairing_and_events(env, monkeypatch):
    monkeypatch.setattr(runtime.requests, "stream_chat", text_stream("hello"))
    server, out = make_server(env)

    await server._handle_line(b'{"id":7,"type":"submit","message":"do it"}\n')
    records_now = records(out)
    response = next(r for r in records_now if r["type"] == "response")
    assert response["id"] == 7 and response["command"] == "submit" and response["success"] is True
    assert response["data"]["run_id"]
    assert response["data"]["session_id"] == server.session_id

    # 等运行结束，收集事件。
    await asyncio.wait_for(server._run.task, timeout=10)
    events = [r for r in records(out) if r["type"] == "event"]
    assert events, "运行事件应写入 stdout"
    assert events[0]["kind"] == "run_start" and events[-1]["kind"] == "run_end"
    assert len({e["run_id"] for e in events}) == 1
    assert events[0]["run_id"] == response["data"]["run_id"]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["data"]["stop_reason"] == "done"
    # 每个事件都带 type 判别字段，且与 RunEvent 载荷并存。
    assert all("version" in e and "kind" in e and "data" in e for e in events)


async def test_status_subscribe_and_unsubscribe(env, monkeypatch):
    monkeypatch.setattr(runtime.requests, "stream_chat", text_stream("hi"))
    server, out = make_server(env)

    await server._dispatch({"id": 1, "type": "status"})
    status = next(r for r in records(out) if r.get("id") == 1)
    assert status["success"] is True
    assert status["data"]["busy"] is False
    assert status["data"]["subscribed"] is True
    assert status["data"]["session_id"] is None

    await server._dispatch({"id": 2, "type": "unsubscribe"})
    assert server.subscribed is False
    await server._dispatch({"id": 3, "type": "subscribe"})
    assert server.subscribed is True


async def test_busy_rejection_and_stop(env, monkeypatch):
    release = asyncio.Event()

    async def slow_stream(*args, **kwargs):
        yield StreamEvent("text_delta", text="partial")
        await release.wait()
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", slow_stream)
    server, out = make_server(env)

    await server._handle_line(b'{"id":1,"type":"submit","message":"slow"}\n')
    assert server._run is not None and not server._run.task.done()

    # 运行中再次提交：明确忙碌，不新建运行。
    await server._dispatch({"id": 2, "type": "submit", "message": "again"})
    busy = next(r for r in records(out) if r.get("id") == 2)
    assert busy["success"] is False and busy["data"]["busy"] is True

    # 状态显示忙碌。
    await server._dispatch({"id": 3, "type": "status"})
    status = next(r for r in records(out) if r.get("id") == 3)
    assert status["data"]["busy"] is True and status["data"]["run_id"]

    # 停止：取消运行，返回 cancelled。
    await server._dispatch({"id": 4, "type": "stop"})
    stop = next(r for r in records(out) if r.get("id") == 4)
    assert stop["success"] is True and stop["data"]["stopped"] is True
    assert stop["data"]["stop_reason"] == "cancelled"
    assert server._run.task.done()
    # 取消仍会写出 run_end，事件流完整。
    events = [r for r in records(out) if r["type"] == "event"]
    assert events[-1]["kind"] == "run_end"
    assert events[-1]["data"]["stop_reason"] == "cancelled"


async def test_malformed_unknown_and_crlf(env):
    server, out = make_server(env)

    # 非 JSON。
    await server._handle_line(b"not json\n")
    # 非对象。
    await server._handle_line(b"[1,2,3]\n")
    # 非法 UTF-8。
    await server._handle_line(b"\xff\xfe\n")
    # 缺少 type。
    await server._handle_line(b'{"id":9}\n')
    # 未知命令。
    await server._handle_line(b'{"id":10,"type":"nope"}\n')
    # CRLF 结尾仍可解析。
    await server._handle_line(b'{"id":11,"type":"status"}\r\n')

    parsed = records(out)
    assert [r["success"] for r in parsed[:5]] == [False] * 5
    assert parsed[0]["error"].startswith("JSON")
    assert parsed[1]["error"].startswith("请求必须是 JSON 对象")
    assert "UTF-8" in parsed[2]["error"]
    assert parsed[3]["error"].startswith("缺少字符串字段 type")
    assert parsed[4]["error"].startswith("未知命令")
    assert parsed[5]["id"] == 11 and parsed[5]["success"] is True


async def test_persistent_session_second_submit(env, monkeypatch):
    monkeypatch.setattr(runtime.requests, "stream_chat", text_stream("answer"))
    server, out = make_server(env)

    await server._handle_line(b'{"id":1,"type":"submit","message":"first"}\n')
    await asyncio.wait_for(server._run.task, timeout=10)
    first_session = server.session_id
    assert first_session

    await server._handle_line(b'{"id":2,"type":"submit","message":"second"}\n')
    await asyncio.wait_for(server._run.task, timeout=10)
    responses = [r for r in records(out) if r["type"] == "response"]
    assert [r["success"] for r in responses] == [True, True]
    # 同一连接续接同一会话。
    assert server.session_id == first_session
    assert responses[1]["data"]["session_id"] == first_session
    # 两次运行的 run_id 不同。
    assert responses[0]["data"]["run_id"] != responses[1]["data"]["run_id"]


async def test_serve_eof_exits_zero(env):
    import io

    out = io.BytesIO()
    config = Config.from_env(workspace=str(env))
    stdin = io.BytesIO(b'{"id":1,"type":"status"}\n')
    server = RpcServer(config, stdin=stdin, stdout=out)
    code = await asyncio.wait_for(server.serve(), timeout=10)
    assert code == 0
    parsed = records(out)
    assert parsed[0]["type"] == "response" and parsed[0]["id"] == 1


async def test_serve_output_failure_returns_two(env):
    """写失败（模拟断管）时 serve() 返回约定退出码 2，而不是 0/1。"""
    import io

    class BrokenOut(io.RawIOBase):
        def writable(self):
            return True

        def write(self, b):
            raise OSError(22, "Invalid argument")

    config = Config.from_env(workspace=str(env))
    stdin = io.BytesIO(b'{"id":1,"type":"status"}\n')
    server = RpcServer(config, stdin=stdin, stdout=BrokenOut())
    code = await asyncio.wait_for(server.serve(), timeout=10)
    assert code == 2
    assert server._output_failed is True


def _controllable_stream(state):
    async def stream(*args, **kwargs):
        state["calls"] += 1
        n = state["calls"]
        if n == 1:
            # 首个运行保持活跃，等待 stop 取消。
            yield StreamEvent("text_delta", text="partial")
            await state["release"].wait()
            yield StreamEvent("done", finish_reason="stop")
        else:
            yield StreamEvent("text_delta", text=f"answer-{n}")
            yield StreamEvent("done", finish_reason="stop")
    return stream


async def _await_running_model(state, server):
    """等首个运行真正进入模型等待，确保 stop 命中活跃运行。"""
    for _ in range(1000):
        if state["calls"] >= 1 and server._run is not None and not server._run.task.done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("首个运行未进入模型等待")


async def test_new_starts_independent_session_after_stop(env, monkeypatch):
    """停止后在同一连接用 new 启动独立新会话：新 session_id/run_id，旧会话不重放。"""
    state = {"calls": 0, "release": asyncio.Event()}
    monkeypatch.setattr(runtime.requests, "stream_chat", _controllable_stream(state))
    server, out = make_server(env)

    await server._handle_line(b'{"id":1,"type":"submit","message":"first task"}\n')
    first_session = server.session_id
    first_run = next(r for r in records(out) if r.get("id") == 1)["data"]["run_id"]
    assert first_session
    await _await_running_model(state, server)

    # 停止首个运行（cancelled），旧会话被保存且不自动重放。
    await server._dispatch({"id": 2, "type": "stop"})
    stop = next(r for r in records(out) if r.get("id") == 2)
    assert stop["success"] is True and stop["data"]["stop_reason"] == "cancelled"

    # 同一连接上 new：启动独立新会话，新 session_id 与 run_id。
    await server._handle_line(b'{"id":3,"type":"new","message":"second task"}\n')
    new_resp = next(r for r in records(out) if r.get("id") == 3)
    assert new_resp["success"] is True
    assert new_resp["data"]["session_id"] != first_session
    assert new_resp["data"]["run_id"] != first_run
    await asyncio.wait_for(server._run.task, timeout=10)

    # 旧会话作为历史引用，不参与新运行；状态里可查。
    assert server.session_id == new_resp["data"]["session_id"]
    assert server.previous_session_id == first_session
    await server._dispatch({"id": 4, "type": "status"})
    status = next(r for r in records(out) if r.get("id") == 4)
    assert status["data"]["session_id"] == new_resp["data"]["session_id"]
    assert status["data"]["previous_session_id"] == first_session

    # 旧会话仍可经既有机制加载，且保留 cancelled 状态与原任务。
    store = SessionStore(str(env / "sessions"))
    old_state = store.load(first_session)
    assert old_state.stop_reason == "cancelled"
    assert [m["content"] for m in old_state.messages if m["role"] == "user"] == ["first task"]
    # 新会话独立，只含新任务，未重放旧任务。
    new_state = store.load(new_resp["data"]["session_id"])
    assert [m["content"] for m in new_state.messages if m["role"] == "user"] == ["second task"]


async def test_new_rejected_while_busy(env, monkeypatch):
    """运行中 new 与 submit 一样被忙碌拒绝，避免重叠运行。"""
    state = {"calls": 0, "release": asyncio.Event()}
    monkeypatch.setattr(runtime.requests, "stream_chat", _controllable_stream(state))
    server, out = make_server(env)

    await server._handle_line(b'{"id":1,"type":"submit","message":"slow"}\n')
    assert server._run is not None and not server._run.task.done()
    await server._dispatch({"id": 2, "type": "new", "message": "other"})
    busy = next(r for r in records(out) if r.get("id") == 2)
    assert busy["success"] is False and busy["data"]["busy"] is True
    # 仍在原运行，未被 new 抢占。
    assert server._run.task is not None and not server._run.task.done()
    await server._dispatch({"id": 3, "type": "stop"})


async def test_plain_submit_after_cancel_is_rejected(env, monkeypatch):
    """取消后普通 submit 不绕过守卫、不自动重放旧轮：返回失败，会话不变。"""
    state = {"calls": 0, "release": asyncio.Event()}
    monkeypatch.setattr(runtime.requests, "stream_chat", _controllable_stream(state))
    server, out = make_server(env)

    await server._handle_line(b'{"id":1,"type":"submit","message":"first"}\n')
    first_session = server.session_id
    await _await_running_model(state, server)
    await server._dispatch({"id": 2, "type": "stop"})

    # 取消后普通 submit：既有守卫拒绝（未完成会话不能续接下一轮）。
    await server._handle_line(b'{"id":3,"type":"submit","message":"second"}\n')
    resp = next(r for r in records(out) if r.get("id") == 3)
    assert resp["success"] is False
    assert "cancelled" in resp["error"]
    # 会话未变，也没有新运行接管旧会话。
    assert server.session_id == first_session
    assert server.previous_session_id is None


# --------------------------------------------------------------------------- #
# 真实进程回环 + 本地假 SSE 模型
# --------------------------------------------------------------------------- #

def _sse(payload: dict) -> bytes:
    return ("data: " + json.dumps(payload) + "\n\n").encode("utf-8")


def _chunk(choices, usage=None) -> dict:
    body = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "test-model",
        "choices": choices,
    }
    if usage is not None:
        body["usage"] = usage
    return body


class _FakeModel:
    """第一轮返回 read 工具调用，第二轮返回文本并结束。"""

    def __init__(self) -> None:
        self.calls = 0
        self.lock = threading.Lock()

    def stream(self):
        with self.lock:
            self.calls += 1
            call = self.calls
        if call == 1:
            yield _sse(_chunk([{
                "index": 0,
                "delta": {"tool_calls": [{
                    "index": 0, "id": "call-1", "type": "function",
                    "function": {"name": "read", "arguments": '{"path":"note.txt"}'},
                }]},
                "finish_reason": None,
            }]))
            yield _sse(_chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]))
        else:
            yield _sse(_chunk([{"index": 0, "delta": {"content": "the-answer"}, "finish_reason": None}]))
            yield _sse(_chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}]))
        yield _sse(_chunk([], usage={"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}))
        yield b"data: [DONE]\n\n"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):  # 静默
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if length:
            self.server.bodies.append(json.loads(self.rfile.read(length)))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for chunk in self.server.model.stream():
            self.wfile.write(chunk)
            self.wfile.flush()
        self.close_connection = True


def _start_model_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.bodies = []
    server.model = _FakeModel()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class _Client:
    def __init__(self, proc):
        self.proc = proc
        self.queue: Queue = Queue()
        self.reader = threading.Thread(target=self._pump, daemon=True)
        self.reader.start()

    def _pump(self):
        for line in self.proc.stdout:
            self.queue.put(line)
        self.queue.put(None)

    def send(self, obj) -> None:
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def next(self, timeout=15.0):
        try:
            return self.queue.get(timeout=timeout)
        except Empty:
            raise AssertionError("等待 RPC 输出超时") from None

    def read_until(self, predicate, timeout=15.0):
        collected = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.next(timeout=max(0.1, deadline - time.monotonic()))
            assert line is not None, "进程提前关闭了 stdout"
            record = json.loads(line)
            collected.append(record)
            if predicate(record):
                return collected
        raise AssertionError("未在超时内看到期望记录")


def _spawn(env_dir: Path, base_url: str, *options, rpc_token=""):
    home = env_dir / "empty-home"
    home.mkdir(exist_ok=True)
    environ = dict(os.environ)
    environ.update({
        "PYTHONPATH": str(SRC),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "AGENT_API_KEY": "synthetic-key",
        "AGENT_BASE_URL": base_url,
        "AGENT_MODEL": "test-model",
        "AGENT_RPC_TOKEN": rpc_token,
        "NO_PROXY": "127.0.0.1",
        "AGENT_SESSION_DIR": str(env_dir / "sessions"),
        "HOME": str(home),
        "USERPROFILE": str(home),
    })
    return subprocess.Popen(
        [sys.executable, "-c",
         "from coding_agent.cli.main import main; main()",
         "rpc", "--workspace", str(env_dir), "--sessions-dir", str(env_dir / "sessions"), *options],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", cwd=str(env_dir), env=environ,
    )


def test_tcp_cli_rejects_missing_token(tmp_path):
    with _spawn(tmp_path, "http://127.0.0.1:1", "--listen", "0") as proc:
        stdout, stderr = proc.communicate(timeout=15)
    assert proc.returncode == 2
    assert stdout == ""
    assert "AGENT_RPC_TOKEN" in stderr and "RPC listening" not in stderr


def test_tcp_cli_real_process_with_fake_model(tmp_path):
    (tmp_path / "note.txt").write_text("workspace note", encoding="utf-8")
    model, _ = _start_model_server()
    base_url = f"http://127.0.0.1:{model.server_port}/v1"
    with _spawn(tmp_path, base_url, "--listen", "0", rpc_token=RPC_TOKEN) as proc:
        ready: Queue = Queue()
        threading.Thread(target=lambda: ready.put(proc.stderr.readline()), daemon=True).start()
        try:
            address = ready.get(timeout=15).strip()
            assert address.startswith("RPC listening on 127.0.0.1:")
            host, port = address.removeprefix("RPC listening on ").split(":")
            with socket.create_connection((host, int(port)), timeout=15) as conn, conn.makefile("rb") as stream:
                conn.sendall((json.dumps({"type": "auth", "token": RPC_TOKEN}) + "\n").encode())
                assert json.loads(stream.readline()) == {
                    "type": "response", "command": "auth", "success": True,
                }
                conn.sendall(b'{"type":"submit","id":1,"message":"read then answer"}\r\n')
                events, responses = [], {}
                while not responses.get(1) or not events or events[-1]["kind"] != "run_end":
                    record = json.loads(stream.readline())
                    if record["type"] == "event":
                        events.append(record)
                    else:
                        responses[record["id"]] = record
                response = responses[1]
                assert response["success"] and events[-1]["data"]["persisted"]
                assert {e["run_id"] for e in events} == {response["data"]["run_id"]}
                assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
                tool_events = [e for e in events if e["kind"] in ("tool_start", "tool_end")]
                assert [e["kind"] for e in tool_events] == ["tool_start", "tool_end"]
                assert [e["data"]["tool_call_id"] for e in tool_events] == ["call-1", "call-1"]
                conn.sendall(b'{"type":"shutdown","id":2}\n')
                assert json.loads(stream.readline())["id"] == 2
                assert stream.readline() == b""
                assert proc.poll() is None
        finally:
            proc.kill()
            stdout, stderr = proc.communicate(timeout=10)
            model.shutdown()
            model.server_close()
        assert stdout == "" and RPC_TOKEN not in stderr


async def _socket_record(reader):
    return json.loads(await asyncio.wait_for(reader.readline(), 10))


async def _socket_send(writer, **record):
    writer.write((json.dumps(record) + "\n").encode())
    await writer.drain()


async def test_tcp_rejects_unauthenticated_or_partial_connections(env, monkeypatch):
    monkeypatch.setattr(rpc_tcp, "AUTH_TIMEOUT", 0.5)
    monkeypatch.setattr(rpc_tcp, "MAX_REQUEST", 128)
    config = Config.from_env(workspace=str(env))
    async with rpc_tcp.listen_rpc(config, 0, RPC_TOKEN) as server:
        address = server.sockets[0].getsockname()
        for line in (b'{"type":"status"}\n', b"malformed\n",
                     b'{"type":"auth","token":"wrong","token":"' + RPC_TOKEN.encode() + b'"}\n',
                     b'{"type":"auth","session_id":1,"token":"' + RPC_TOKEN.encode() + b'"}\n',
                     b'{"type":"auth","token":"wrong"}\n'):
            reader, writer = await asyncio.open_connection(*address)
            writer.write(line)
            failure = await _socket_record(reader)
            assert failure == {"type": "response", "command": "auth",
                               "success": False, "error": "RPC 鉴权失败。"}
            assert await asyncio.wait_for(reader.read(), 2) == b""
            writer.close()
            await writer.wait_closed()
        reader, writer = await asyncio.open_connection(*address)
        writer.write(b'{"type":"auth"')
        assert await asyncio.wait_for(reader.read(), 2) == b""
        writer.close()
        await writer.wait_closed()
        reader, writer = await asyncio.open_connection(*address)
        await _socket_send(writer, type="auth", token=RPC_TOKEN)
        assert (await _socket_record(reader))["success"]
        writer.write(b" " * 128 + b"\n")
        assert await asyncio.wait_for(reader.read(), 2) == b""
        writer.close()
        await writer.wait_closed()
    assert not list((env / "sessions").glob("*.jsonl"))


async def test_tcp_client_run_subscription_stop_and_disconnect_are_isolated(env, monkeypatch):
    async def slow_stream(*args, **kwargs):
        yield StreamEvent("text_delta", text=RPC_TOKEN)
        await asyncio.Future()

    monkeypatch.setattr(runtime.requests, "stream_chat", slow_stream)
    config = Config.from_env(workspace=str(env))
    async with rpc_tcp.listen_rpc(config, 0, RPC_TOKEN) as server:
        address = server.sockets[0].getsockname()
        a, wa = await asyncio.open_connection(*address)
        b, wb = await asyncio.open_connection(*address)
        try:
            for reader, writer in ((a, wa), (b, wb)):
                await _socket_send(writer, type="auth", token=RPC_TOKEN)
                assert (await _socket_record(reader))["success"]
            await _socket_send(wb, type="unsubscribe", id=1)
            assert (await _socket_record(b))["data"] == {"subscribed": False}
            await _socket_send(wa, type="submit", id=2, message="first")
            await _socket_send(wb, type="submit", id=2, message="second")
            assert (await _socket_record(a))["kind"] == "run_start"
            first = (await _socket_record(a))["data"]
            second = (await _socket_record(b))["data"]
            assert first["session_id"] != second["session_id"] and first["run_id"] != second["run_id"]
            await _socket_send(wa, type="stop", id=3)
            events = []
            while (record := await _socket_record(a)).get("id") != 3:
                assert record["type"] == "event" and record["run_id"] == first["run_id"]
                assert RPC_TOKEN not in json.dumps(record)
                events.append(record)
            assert record["data"] == {"stopped": True, "stop_reason": "cancelled"}
            assert events[-1]["kind"] == "run_end" and events[-1]["data"]["persisted"]
            await _socket_send(wa, type="shutdown", id=4)
            assert (await _socket_record(a))["id"] == 4
            assert await asyncio.wait_for(a.read(), 2) == b""
            await _socket_send(wb, type="status", id=5)
            status = await _socket_record(b)
            assert status["id"] == 5 and status["data"]["run_id"] == second["run_id"]
            assert status["data"]["subscribed"] is False
            wb.write_eof()
            assert await asyncio.wait_for(b.read(), 10) == b""
            store = SessionStore(str(env / "sessions"))
            for session in (first["session_id"], second["session_id"]):
                with store.claim(session):
                    assert store.load(session).stop_reason == "cancelled"
        finally:
            for writer in (wa, wb):
                writer.close()
                await writer.wait_closed()


async def test_tcp_listener_cancellation_saves_run_before_exit(env, monkeypatch):
    async def slow_stream(*args, **kwargs):
        yield StreamEvent("text_delta", text="partial")
        await asyncio.Future()

    monkeypatch.setattr(runtime.requests, "stream_chat", slow_stream)
    ready = asyncio.Queue()
    monkeypatch.setattr(rpc_tcp, "print", lambda message, **kwargs: ready.put_nowait(message),
                        raising=False)
    config = Config.from_env(workspace=str(env))
    server_task = asyncio.create_task(rpc_tcp.run_rpc_tcp(config, 0, RPC_TOKEN))
    writer = None
    try:
        address = await asyncio.wait_for(ready.get(), 5)
        host, port = address.removeprefix("RPC listening on ").split(":")
        reader, writer = await asyncio.open_connection(host, int(port))
        await _socket_send(writer, type="auth", token=RPC_TOKEN)
        assert (await _socket_record(reader))["success"]
        await _socket_send(writer, type="submit", id=1, message="cancel on server exit")
        assert (await _socket_record(reader))["kind"] == "run_start"
        response = await _socket_record(reader)
        assert response["id"] == 1 and response["success"]
        server_task.cancel()
        done, _ = await asyncio.wait({server_task}, timeout=5)
        assert server_task in done and server_task.cancelled()
        session = response["data"]["session_id"]
        store = SessionStore(str(env / "sessions"))
        with store.claim(session):
            assert store.load(session).stop_reason == "cancelled"
    finally:
        if writer is not None:
            writer.close()
            await writer.wait_closed()
        if not server_task.done():
            server_task.cancel()
        await asyncio.gather(server_task, return_exceptions=True)


@pytest.mark.parametrize("disconnect", ["eof", "listener"])
async def test_tcp_cancels_run_before_start_on_disconnect(env, monkeypatch, disconnect):
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    cleaned = asyncio.Event()
    release = asyncio.Event()
    model_calls = []

    @asynccontextmanager
    async def preflight(*args, **kwargs):
        entered.set()
        try:
            await release.wait()
            yield "synthetic preflight", False, None
        except asyncio.CancelledError:
            cancelled.set()
            raise
        finally:
            cleaned.set()

    def unexpected_model(*args, **kwargs):
        model_calls.append(True)
        pytest.fail("cancelled preflight must not call the model")

    monkeypatch.setattr(runtime, "_expand_user_input", preflight)
    monkeypatch.setattr(runtime.requests, "stream_chat", unexpected_model)
    ready = asyncio.Queue()
    monkeypatch.setattr(rpc_tcp, "print", lambda message, **kwargs: ready.put_nowait(message),
                        raising=False)
    config = Config.from_env(workspace=str(env))
    server_task = asyncio.create_task(rpc_tcp.run_rpc_tcp(config, 0, RPC_TOKEN))
    writers = []
    try:
        address = await asyncio.wait_for(ready.get(), 5)
        host, port = address.removeprefix("RPC listening on ").split(":")
        reader, writer = await asyncio.open_connection(host, int(port))
        writers.append(writer)
        await _socket_send(writer, type="auth", token=RPC_TOKEN)
        assert (await _socket_record(reader))["success"]
        await _socket_send(writer, type="submit", id=1, message="block in preflight")
        await asyncio.wait_for(entered.wait(), 5)
        if disconnect == "eof":
            # EOF must be observed even with a complete request buffered behind submit.
            await _socket_send(writer, type="status", id=2)
            writer.write_eof()
        else:
            server_task.cancel()
        await asyncio.wait_for(cancelled.wait(), 2)
        assert await asyncio.wait_for(reader.read(), 2) == b""
        assert not list((env / "sessions").glob("*.jsonl"))
        if disconnect == "listener":
            done, _ = await asyncio.wait({server_task}, timeout=2)
            assert server_task in done and server_task.cancelled()
        else:
            reader, peer = await asyncio.open_connection(host, int(port))
            writers.append(peer)
            await _socket_send(peer, type="auth", token=RPC_TOKEN)
            assert (await _socket_record(reader))["success"]
            await _socket_send(peer, type="status", id=1)
            response = await _socket_record(reader)
            assert response["id"] == 1 and not response["data"]["busy"]
            assert response["data"]["session_id"] is None
        assert cleaned.is_set() and not model_calls
    finally:
        release.set()
        if not server_task.done() and not server_task.cancelling():
            server_task.cancel()
        await asyncio.gather(server_task, return_exceptions=True)
        for writer in writers:
            writer.close()
            await writer.wait_closed()


def test_real_process_loopback_with_fake_model(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MAX_OUTPUT_TOKENS", raising=False)
    (tmp_path / "note.txt").write_text("workspace note", encoding="utf-8")
    server, _ = _start_model_server()
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}/v1"
    proc = _spawn(tmp_path, base_url)
    client = _Client(proc)
    try:
        # 非法行仍返回错误响应，且不破坏后续命令。
        proc.stdin.write("this is not json\n")
        proc.stdin.flush()
        malformed = json.loads(client.next())
        assert malformed["type"] == "response" and malformed["success"] is False

        # 提交任务（CRLF 结尾也应被接受）。运行事件可能与响应交错，
        # 因此按 type/id 收集，直到拿到本次提交的响应。
        proc.stdin.write(json.dumps({"id": 1, "type": "submit", "message": "read then answer"}) + "\r\n")
        proc.stdin.flush()
        preamble = client.read_until(
            lambda r: r.get("type") == "response" and r.get("id") == 1)
        submit = preamble[-1]
        assert submit["type"] == "response" and submit["id"] == 1 and submit["success"] is True
        run_id = submit["data"]["run_id"]
        session_id = submit["data"]["session_id"]

        # 收集本次运行的全部事件，直到 run_end。
        tail = client.read_until(
            lambda r: r.get("type") == "event" and r.get("kind") == "run_end")
        event_only = [r for r in preamble + tail if r.get("type") == "event"]
        assert event_only[0]["kind"] == "run_start"
        assert all(e["run_id"] == run_id for e in event_only)
        assert all(e["session_id"] == session_id for e in event_only)
        assert [e["sequence"] for e in event_only] == list(range(1, len(event_only) + 1))
        assert event_only[-1]["data"]["stop_reason"] == "done"

        assert len(server.bodies) == 2
        assert all("max_tokens" not in body for body in server.bodies)

        # 工具调用与结果按 tool_call_id 配对。
        tool_events = [e for e in event_only if e["kind"] in {"tool_start", "tool_end"}]
        assert [e["kind"] for e in tool_events] == ["tool_start", "tool_end"]
        assert {e["data"]["tool_call_id"] for e in tool_events} == {"call-1"}
        assert tool_events[-1]["data"]["result"]["ok"] is True

        # 状态查询：空闲、同一会话、最近 run。
        client.send({"id": 2, "type": "status"})
        status = json.loads(client.next())
        assert status["id"] == 2 and status["success"] is True
        assert status["data"]["busy"] is False
        assert status["data"]["session_id"] == session_id
        assert status["data"]["last_run_id"] == run_id

        # 正常退出。
        client.send({"id": 3, "type": "shutdown"})
        shutdown = json.loads(client.next())
        assert shutdown["id"] == 3 and shutdown["success"] is True
        code = proc.wait(timeout=15)
        assert code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        server.shutdown()
        server.server_close()
        stderr = proc.stderr.read() if proc.stderr else ""
        assert "Traceback" not in stderr, stderr


def test_real_process_eof_exits_cleanly(tmp_path):
    server, _ = _start_model_server()
    port = server.server_address[1]
    proc = _spawn(tmp_path, f"http://127.0.0.1:{port}/v1")
    try:
        proc.stdin.close()
        code = proc.wait(timeout=15)
        assert code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        server.shutdown()
        server.server_close()


# --------------------------------------------------------------------------- #
# 真实进程：消费端关闭 stdout（断管）必须稳定退出 2
# --------------------------------------------------------------------------- #

class _SlowModel:
    """持续推送 text_delta 的慢模型：运行期间不断写事件，便于在运行中关闭消费端。"""

    def __init__(self) -> None:
        self.release = threading.Event()

    def stream(self):
        for i in range(60):
            yield _sse(_chunk([{
                "index": 0, "delta": {"content": f"t{i}"}, "finish_reason": None,
            }]))
            if self.release.wait(0.05):  # 每 50ms 一个增量，最多约 3 秒
                break
        yield _sse(_chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}]))
        yield _sse(_chunk([], usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}))
        yield b"data: [DONE]\n\n"


def _start_slow_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.bodies = []
    server.model = _SlowModel()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _readline_until(proc, predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            return None
        record = json.loads(line)
        if predicate(record):
            return record
    return None


def test_real_process_broken_pipe_stdin_open_exit_two(tmp_path):
    """关闭 stdout 读端后再发一行：写响应失败，stdin 仍开也应稳定退出 2。"""
    server, _ = _start_model_server()
    port = server.server_address[1]
    proc = _spawn(tmp_path, f"http://127.0.0.1:{port}/v1")
    try:
        # 先确认 stdout 正常可用。
        proc.stdin.write(json.dumps({"id": 1, "type": "status"}) + "\n")
        proc.stdin.flush()
        first = json.loads(proc.stdout.readline())
        assert first["id"] == 1 and first["success"] is True

        # 关闭消费端读端，再发一行；服务写响应时断管，必须退出 2。
        proc.stdout.close()
        try:
            proc.stdin.write(json.dumps({"id": 2, "type": "status"}) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        code = proc.wait(timeout=20)
        assert code == 2
    finally:
        if proc.poll() is None:
            proc.kill()
        server.shutdown()
        server.server_close()
        stderr = proc.stderr.read() if proc.stderr else ""
        assert "Traceback" not in stderr, stderr


def test_real_process_broken_pipe_midrun_both_closed_exit_two(tmp_path):
    """运行中关闭 stdout+stdin（消费端整体消失）：稳定退出 2，运行被清理并持久化。"""
    server, _ = _start_slow_server()
    port = server.server_address[1]
    proc = _spawn(tmp_path, f"http://127.0.0.1:{port}/v1")
    try:
        proc.stdin.write(json.dumps({"id": 1, "type": "submit", "message": "SLOW"}) + "\n")
        proc.stdin.flush()
        submit = _readline_until(
            proc, lambda r: r.get("type") == "response" and r.get("id") == 1)
        assert submit is not None and submit["success"] is True
        session_id = submit["data"]["session_id"]
        # 读到至少一个增量事件，确认运行在持续输出。
        _readline_until(
            proc, lambda r: r.get("type") == "event" and r.get("kind") == "text_delta")

        # 消费端整体消失：关闭 stdout 与 stdin。
        proc.stdout.close()
        try:
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        code = proc.wait(timeout=30)
        assert code == 2

        # 会话经既有机制持久化，含原任务且已收尾（不残留活跃运行）。
        store = SessionStore(str(tmp_path / "sessions"))
        state = store.load(session_id)
        assert [m["content"] for m in state.messages if m["role"] == "user"] == ["SLOW"]
        assert state.stop_reason in {"cancelled", "done"}
    finally:
        if proc.poll() is None:
            proc.kill()
        server.shutdown()
        server.server_close()
        stderr = proc.stderr.read() if proc.stderr else ""
        assert "Traceback" not in stderr, stderr
        assert "Exception ignored" not in stderr, stderr


async def test_foreign_fields_duplicate_keys_and_private_errors(env):
    server, out = make_server(env)
    for frame in (b'{"type":"status","session_id":"foreign"}', b'{"type":"stop","type":"status"}',
                  b'{"type":"unknown-rpc-private-canary-73"}', b'{"id":{"nested":"rpc-private-canary-73"},"type":"status"}',
                  b'{"type":"submit","message":"rpc-private-canary-73","token":"rpc-private-canary-73"}'):
        await server._handle_line(frame + b"\n")
    await server._handle_line(b'{"type":"status"}\n')
    assert [r["success"] for r in records(out)] == [False] * 5 + [True]
    assert b"rpc-private-canary-73" not in out.getvalue() and server.session_id is None
