"""用临时会话验证补答请求和落盘边界。"""

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.console.render import render_state
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


@pytest.mark.parametrize("answer", ["已读取", ""])
async def test_answer_only_request_after_read(tmp_path, monkeypatch, capsys, answer):
    (tmp_path / "input.txt").write_text("sample")
    store = SessionStore(tmp_path / "sessions")
    config = Config(base_url="http://127.0.0.1:1", model="test", api_key="unused",
                    workspace=str(tmp_path), use_summary=False)
    requests = []

    async def stream(messages, schemas, **kwargs):
        requests.append((messages, schemas))
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_name="read", tool_call_id="one",
                              tool_args_raw='{"path":"input.txt"}')
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        if len(requests) == 3 and answer:
            yield StreamEvent("text_delta", text=answer)
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("读取文件", config, store=store)
    saved = store.load(state.session_id)
    assert saved == state and saved.finished == bool(answer)
    assert [bool(tools) for _, tools in requests] == [True, True, False]
    assert "sample" in requests[-1][0][-2]["content"]
    assert [m["role"] for m in saved.messages] == ["user", "assistant", "tool"] + (["assistant"] if answer else [])
    assert store.pending(state.session_id) is None
    if answer:
        assert saved.messages[-1]["content"] == answer
    else:
        render_state(saved)
        assert "模型未给出最终答复" in capsys.readouterr().out
