"""Local SSE faults through the real adapter, no external API."""
import asyncio
import json

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


@pytest.mark.parametrize("phase", ["before", "text", "tool", "cancel", "zero"])
async def test_disconnect_at_chunk_boundaries(phase, tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("coding_agent.host.prompt.Path.home", lambda: tmp_path / "home")
    started = asyncio.Event()
    closed = asyncio.Event()
    requests = []

    async def respond(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(int(x.split(b":")[1]) for x in headers.lower().splitlines()
                          if x.startswith(b"content-length:"))
            await reader.readexactly(length)
            requests.append(1)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: 99999\r\n\r\n")
            if phase != "before":
                delta = {"content": "PRIVATE_FRAGMENT"}
                if phase == "tool":
                    delta = {"tool_calls": [{"index": 0, "id": "x", "type": "function",
                             "function": {"name": "write", "arguments": '{"path":"unsafe","content":'}}]}
                chunk = {"id": "a", "model": "test", "created": 1, "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                if phase == "zero":
                    chunk.update(choices=[], usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
                writer.write(f"data: {json.dumps(chunk)}\n\n".encode())
            await writer.drain()
            if phase == "cancel":
                await reader.read()
        finally:
            writer.close()
            closed.set()

    def observe(event):
        if event.kind == "text_delta":
            started.set()

    store = SessionStore(tmp_path / "sessions")
    async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        config = Config(api_key="PRIVATE_KEY", base_url=f"http://127.0.0.1:{port}/v1",
                        model="test", workspace=str(tmp_path), no_skills=True, max_steps=2,
                        model_max_retries=1 if phase == "tool" else 0)
        job = asyncio.create_task(app.run_task("offline", config, store=store, on_event=observe))
        if phase == "cancel":
            await asyncio.wait_for(started.wait(), 5)
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        else:
            await asyncio.wait_for(job, 5)
        await asyncio.wait_for(closed.wait(), 5)
    [sid] = store.list_sessions()
    [metric] = store.metrics(sid)
    trace = metric["stream"]
    assert trace["phase"] == {"cancel": "text", "zero": "other"}.get(phase, phase)
    assert len(requests) == 1
    if phase == "zero":
        assert metric["usage"]["prompt_tokens"] == metric["usage"]["completion_tokens"] == 0
    else:
        assert metric["usage"] is None
    assert trace["chunks"] == int(phase != "before")
    assert (trace["first"] is None) == (phase == "before")
    assert trace["first"] == trace["last"]
    if phase == "cancel":
        assert metric["outcome"] == "cancelled"
    else:
        assert trace["errors"] and trace["errors"][0] == metric["outcome"]
    assert "PRIVATE" not in json.dumps(metric)
    assert len(store.load(sid).messages) == 1 and not (tmp_path / "unsafe").exists()


async def test_partial_tool_timeout_blocks_retry_and_resumes_cleanly(tmp_path, monkeypatch):
    from agent_ai.openai_compatible import chunk_observer
    from agent_ai.types import StreamEvent

    attempts = []

    async def stream(messages, schemas, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            chunk_observer.get()("tool", None)
            try:
                raise OSError("private message")
            except OSError as cause:
                raise TimeoutError("private message") from cause
        assert not any(m.get("tool_calls") or m["role"] == "tool" for m in messages)
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    config = Config(api_key="offline", base_url="http://127.0.0.1:1", model="test",
                    workspace=str(tmp_path), no_skills=True, model_max_retries=2, max_steps=3)
    store = SessionStore(tmp_path / "sessions")
    state = await app.run_task("task", config, store=store)
    assert state.stop_reason == "model_error:TimeoutError" and len(attempts) == 1
    [metric] = store.metrics(state.session_id)
    assert metric["stream"]["errors"] == ["TimeoutError", "OSError"]
    assert "private message" not in json.dumps(metric)
    final = await app.resume_task(state.session_id, config, store=store)
    assert final.finished and len(attempts) == 2 and len(final.messages) == 2
