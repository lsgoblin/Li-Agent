"""用本机 SSE 注入计数故障，验证实际 SDK 流、会话落盘和后续预算。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.core.context import estimate_prompt_tokens
from coding_agent.host.session.store import SessionStore


@pytest.mark.parametrize(("second_usage", "expected", "tight_budget"), [
    pytest.param(None, None, False, id="absent"),
    pytest.param({"prompt_tokens": 0, "completion_tokens": 0}, (0, 0), False, id="zero"),
    pytest.param({"prompt_tokens": -1, "completion_tokens": 2}, None, False, id="negative-input"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": -1}, None, False, id="negative-output"),
    pytest.param({"prompt_tokens": 1.25, "completion_tokens": 2}, None, False, id="fraction"),
    pytest.param({"prompt_tokens": 1.0, "completion_tokens": 2}, None, False, id="float-input"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": 1.0}, None, False, id="float-output"),
    pytest.param({"prompt_tokens": "12", "completion_tokens": 2}, None, False, id="string-input"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": "2"}, None, False, id="string-output"),
    pytest.param({"prompt_tokens": None, "completion_tokens": 2}, None, False, id="null-input"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": None}, None, False, id="null-output"),
    pytest.param({"completion_tokens": 2}, None, False, id="missing-input"),
    pytest.param({"prompt_tokens": 120}, None, False, id="missing-output"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": 3}, (120, 3), False, id="valid"),
    pytest.param(None, None, True, id="budget-absent"),
    pytest.param({"prompt_tokens": True, "completion_tokens": 2}, None, True, id="budget-boolean-input"),
    pytest.param({"prompt_tokens": 120, "completion_tokens": True}, None, True, id="budget-boolean-output"),
])
async def test_sse_usage_does_not_break_saved_response_or_budget(tmp_path, monkeypatch, second_usage, expected, tight_budget):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("coding_agent.core.prompt.Path.home", lambda: tmp_path / "empty-home")
    (tmp_path / "small.txt").write_text("synthetic tool result", encoding="utf-8")
    (tmp_path / "note.txt").write_text("N" * 2600, encoding="utf-8")
    requests = []
    usages = [
        {"prompt_tokens": 100, "completion_tokens": 2, "total_tokens": 102,
         "prompt_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 10}},
        None if second_usage is None else {"total_tokens": sum(expected) if expected else 128, **second_usage},
        {"prompt_tokens": 150, "completion_tokens": 4, "total_tokens": 154},
    ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            step = len(requests)
            delta = {"role": "assistant", "content": f"Saved answer {step}."}
            finish = "stop"
            if step < 3:
                path = "small.txt" if step == 1 else "note.txt"
                delta["tool_calls"] = [{"index": 0, "id": f"read-{step}", "type": "function",
                                        "function": {"name": "read", "arguments": json.dumps({"path": path})}}]
                finish = "tool_calls"
            header = {"id": f"request-{step}", "model": "synthetic", "object": "chat.completion.chunk", "created": 1}
            chunks = [
                {**header, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                {**header, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
            ]
            if usages[step - 1] is not None:
                chunks.append({**header, "choices": [], "usage": usages[step - 1]})
            body = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    store = SessionStore(tmp_path / "sessions")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            config = Config(api_key="synthetic", base_url=f"http://127.0.0.1:{server.server_port}/v1",
                            model="synthetic", workspace=str(tmp_path), no_skills=True, use_summary=False,
                            context_token_budget=16_500 if tight_budget else 40_000,
                            max_steps=3, model_max_retries=0)
            state = await app.run_task("T" * 4300, config, store=store)
        finally:
            server.shutdown()
            thread.join()

    assert len(requests) == state.step == 3
    assert store.load(state.session_id) == state
    assert [m["content"] for m in state.messages if m["role"] == "assistant"] == [
        f"Saved answer {step}." for step in range(1, state.step + 1)
    ]
    metrics = store.metrics(state.session_id)
    first, second = metrics[:2]
    assert first["usage"] == {"prompt_tokens": 100, "completion_tokens": 2,
                              "cache_read_tokens": 40, "cache_write_tokens": 10}
    assert second["outcome"] == "tool_calls"
    if tight_budget:
        minimum = [*requests[0]["messages"], *state.messages[-3:-1]]
        assert estimate_prompt_tokens(minimum, tools=requests[0]["tools"]) > config.input_token_budget
        assert "已截断" in requests[2]["messages"][-1]["content"]
        assert "N" * 2600 in state.messages[-2]["content"]
        assert estimate_prompt_tokens(requests[2]["messages"], tools=requests[2]["tools"]) <= config.input_token_budget

    assert state.finished and state.stop_reason == "done"
    prompt, completion = expected or (0, 0)
    assert (state.tokens_in, state.tokens_out) == (250 + prompt, 6 + completion)
    assert second["usage"] == (None if expected is None else {
        "prompt_tokens": prompt, "completion_tokens": completion,
        "cache_read_tokens": None, "cache_write_tokens": None,
    })
    assert metrics[2]["usage"]["prompt_tokens"] == 150

    def rough(request):
        return estimate_prompt_tokens(request["messages"], tools=request["tools"])

    next_estimate = rough(requests[2])
    if prompt:
        next_estimate += prompt - rough(requests[1])
    assert store.diagnostics(state.session_id)["request"]["input_estimate"] == next_estimate
