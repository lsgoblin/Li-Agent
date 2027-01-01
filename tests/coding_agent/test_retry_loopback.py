"""正常入口 + 本地回环模型桩的重试证据。

真实 HTTP/SSE 经 openai SDK 映射为状态码与响应头，再由主循环有限重试。
服务端记录每次请求体，用来断言尝试次数、请求视图复用和工具不重放。
"""
import asyncio
import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_ai.types import StreamEvent
from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.host import runtime as app
from coding_agent.host.console.json_events import encode_line, event_record
from coding_agent.host.config import Config, ModelProfile
from coding_agent.host.session.store import SessionStore


def _chunk(delta, finish_reason=None, model="test-model"):
    return {
        "id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 0,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


def text_response(text, finish_reason="stop"):
    return {"chunks": [
        _chunk({"content": text}),
        _chunk({}, finish_reason),
    ]}


def tool_response(call_id, name, arguments):
    return {"chunks": [
        _chunk({"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                "function": {"name": name, "arguments": arguments}}]}),
        _chunk({}, "tool_calls"),
    ]}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        body = json.loads(raw or b"{}")
        with self.server.lock:
            self.server.requests.append({"path": self.path, "body": body})
            index = len(self.server.requests) - 1
            script = self.server.script
            spec = script[index] if index < len(script) else script[-1]

        status = spec.get("status", 200)
        if status != 200:
            payload = json.dumps({"error": {
                "message": spec.get("message", "error"), "type": "test", "code": None,
            }}).encode()
            self.send_response(status)
            for name, value in spec.get("headers", {}).items():
                self.send_header(name, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in spec["chunks"]:
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.flush()
        if not spec.get("truncate"):
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        self.close_connection = True


class LoopbackModel:
    def __init__(self, script):
        self.script = script
        self.requests = []
        self.lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.script = script
        self.server.requests = self.requests
        self.server.lock = self.lock
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self):
        host, port = self.server.server_address
        return f"http://{host}:{port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _config(tmp_path, base_url, **overrides):
    return Config(api_key="unused", base_url=base_url, model="test-model",
                  workspace=str(tmp_path), session_dir=str(tmp_path / "sessions"),
                  use_summary=False, **overrides)


async def test_loopback_5xx_then_success_emits_paired_retry_events(tmp_path):
    server = LoopbackModel([{"status": 500}, text_response("ok")])
    events = []
    with server:
        state = await app.run_task("hi", _config(tmp_path, server.base_url, model_max_retries=2),
                                   on_event=events.append)
    assert state.finished and state.stop_reason == "done"
    assert len(server.requests) == 2
    waits = [e for e in events if e.kind == "retry_wait"]
    assert len(waits) == 1
    assert waits[0].data == {"attempt": 1, "max_retries": 2, "delay": 1.0,
                             "reason": "InternalServerError"}
    ends = [e for e in events if e.kind == "retry_end"]
    assert [(e.data["outcome"], e.data["attempt"]) for e in ends] == [("请求已恢复", 1)]
    # JSONL 出口沿用同一事件记录，重试事件可直接消费。
    lines = [encode_line(event_record(e, ("unused",))) for e in events
             if e.kind in ("retry_wait", "retry_end")]
    assert len(lines) == 2
    assert json.loads(lines[0])["data"]["delay"] == 1.0


async def test_loopback_auth_error_fails_fast_without_retry(tmp_path):
    server = LoopbackModel([{"status": 401}])
    events = []
    with server:
        state = await app.run_task("hi", _config(tmp_path, server.base_url, model_max_retries=2),
                                   on_event=events.append)
    assert not state.finished
    assert state.stop_reason == "model_error:AuthenticationError"
    assert len(server.requests) == 1
    assert not [e for e in events if e.kind == "retry_wait"]
    errors = [e for e in events if e.kind == "error"]
    assert errors and errors[0].data["http_status"] == 401


@pytest.mark.parametrize("limit", [None, 4000])
async def test_loopback_403_catalog_switch_resumes_with_model_effort_and_keeps_tool_history(tmp_path, monkeypatch, limit):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = LoopbackModel([
        tool_response("write-once", "write", '{"path":"marker.txt","content":"once"}'),
        {"status": 403},
        text_response("resumed"),
    ])
    events = []
    with server:
        config = _config(tmp_path, server.base_url, max_steps=3, model_max_retries=2,
                         model_profiles={"backup": ModelProfile(reasoning_effort="high")})
        if limit is not None:
            config = replace(config, max_output_tokens=limit)
        store = SessionStore(config.session_dir)
        first = await app.run_task("write a marker", config, store=store, on_event=events.append)
        assert first.stop_reason == "model_error:PermissionDeniedError" and first.step == 2
        assert (tmp_path / "marker.txt").read_text(encoding="utf-8") == "once"
        assert len(server.requests) == 2

        await app.switch_model(first.session_id, "backup", config, store=store)
        assert len(server.requests) == 2 and store.load(first.session_id) == first
        final = await app.resume_task(first.session_id, replace(config, max_steps=100),
                                      store=store, on_event=events.append)

    requests = [record["body"] for record in server.requests]
    assert [body["model"] for body in requests] == ["test-model", "test-model", "backup"]
    assert all("reasoning_effort" not in body for body in requests[:2])
    assert requests[-1]["reasoning_effort"] == "high"
    if config.max_output_tokens is None:
        assert all("max_tokens" not in body for body in requests)
    else:
        assert all(body["max_tokens"] == config.max_output_tokens for body in requests)
    assert requests[-1]["messages"] == requests[1]["messages"]
    assert sum(event.kind == "tool_start" for event in events) == 1
    assert final.finished and final.step == 3 and final.turn_start_step == first.turn_start_step
    assert final.messages[:len(first.messages)] == first.messages


async def test_loopback_cancel_during_wait_makes_no_extra_request(tmp_path):
    server = LoopbackModel([{"status": 500}])
    waiting = asyncio.Event()
    events = []

    def observe(event):
        events.append(event)
        if event.kind == "retry_wait":
            waiting.set()

    with server:
        task = asyncio.create_task(app.run_task(
            "hi", _config(tmp_path, server.base_url, model_max_retries=3), on_event=observe))
        await asyncio.wait_for(waiting.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(server.requests) == 1
    assert any(e.kind == "retry_end" and e.data["outcome"] == "重试已取消" for e in events)
    assert events[-1].kind == "run_end" and events[-1].data["stop_reason"] == "cancelled"


async def test_loopback_retry_after_tool_reuses_view_and_never_replays(tmp_path):
    args = '{"command":"printf once >> marker.txt"}'
    server = LoopbackModel([
        tool_response("once", "bash", args),
        {"status": 500, "headers": {"Retry-After": "1.25"}},
        text_response("done"),
    ])
    events = []
    with server:
        state = await app.run_task("hi", _config(tmp_path, server.base_url, model_max_retries=2),
                                   on_event=events.append)
    assert state.finished and state.step == 2
    assert len(server.requests) == 3
    assert (tmp_path / "marker.txt").read_text() == "once"
    # 重试属于同一主循环步，复用完全相同的模型请求视图。
    assert server.requests[1]["body"]["messages"] == server.requests[2]["body"]["messages"]
    waits = [e for e in events if e.kind == "retry_wait"]
    assert len(waits) == 1 and waits[0].data["delay"] == 1.25
    store = SessionStore(tmp_path / "sessions")
    assert store.last_request(state.session_id)["step"] == 2


async def test_loopback_partial_stream_does_not_retry(tmp_path):
    # 收到正文分片后断流：可见进展已产生，不能再发请求。
    server = LoopbackModel([{"chunks": [_chunk({"content": "partial"})], "truncate": True}])
    events = []
    with server:
        state = await app.run_task("hi", _config(tmp_path, server.base_url, model_max_retries=2),
                                   on_event=events.append)
    assert not state.finished
    assert state.stop_reason.startswith("model_error:")
    assert len(server.requests) == 1
    assert not [e for e in events if e.kind == "retry_wait"]
    assert any(e.kind == "text_delta" and e.data["text"] == "partial" for e in events)


async def test_loopback_retry_then_length_still_pairs_retry_end(tmp_path):
    # 500 后重试成功，但模型因输出上限停止：重试已结束，不能留下孤立 retry_wait。
    server = LoopbackModel([{"status": 500}, text_response("cut", finish_reason="length")])
    events = []
    with server:
        state = await app.run_task("hi", _config(tmp_path, server.base_url, model_max_retries=2),
                                   on_event=events.append)
    assert state.stop_reason == "model_length"
    assert len(server.requests) == 2
    waits = [e for e in events if e.kind == "retry_wait"]
    ends = [e for e in events if e.kind == "retry_end"]
    assert len(waits) == 1 and len(ends) == 1
    assert ends[0].data["outcome"] == "请求已恢复"


@pytest.mark.parametrize("second,outcome,stop_reason", [
    ([StreamEvent(kind="done", finish_reason="stop"),
      StreamEvent(kind="text_delta", text="late")], "重试失败", "invalid_response"),
    ([StreamEvent(kind="text_delta", text="no-done")], "重试失败", "invalid_response"),
    ([StreamEvent(kind="tool_call", tool_call_id="", tool_name="bash", tool_args_raw="{}"),
      StreamEvent(kind="done", finish_reason="tool_calls")], "重试失败", "invalid_response"),
    ([StreamEvent(kind="done", finish_reason="length")], "请求已恢复", "model_length"),
])
async def test_retry_then_protocol_rejection_pairs_retry_end(second, outcome, stop_reason):
    attempts = []

    async def stream(messages, schemas):
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError()
        for event in second:
            yield event

    events = []
    state = await run("task", stream=stream, tools=ToolRegistry(), max_retries=2,
                      retry_base_delay=0, on_event=events.append)
    assert state.stop_reason == stop_reason
    assert len(attempts) == 2
    waits = [e for e in events if e.kind == "retry_wait"]
    ends = [e for e in events if e.kind == "retry_end"]
    assert len(waits) == 1 and len(ends) == 1
    assert ends[0].data["outcome"] == outcome
