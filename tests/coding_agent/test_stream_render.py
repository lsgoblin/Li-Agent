"""渲染通知的纯本地检查；不作为模型能力验收。"""

from io import StringIO

from rich.console import Console

from agent_core.events import RunEvent
from agent_core.state import AgentState
from agent_core.tools import ToolResult
from coding_agent.host.console import render


def setup_renderer(monkeypatch, *, verbose=False):
    out, err = StringIO(), StringIO()
    monkeypatch.setattr(render, "console", Console(file=out, width=120))
    monkeypatch.setattr(render, "status_console", Console(file=err, width=120))
    return render.StreamRenderer("model", verbose_tools=verbose), out, err


def event(kind, **data):
    return RunEvent(kind, "run", 1, "session", 1, data)


def test_text_is_immediate_literal_and_not_repeated(monkeypatch):
    renderer, out, err = setup_renderer(monkeypatch)
    renderer(event("turn_start"))
    pieces = ["中文 [re", "d]正文[/red] :smile:\n", "```py\nx = 1\n```"]
    for piece in pieces:
        renderer(event("text_delta", text=piece, message_index=1))
    text = "".join(pieces)
    assert out.getvalue() == text
    renderer(event("message_end"))
    renderer.finish(AgentState(messages=[{"role": "user", "content": "task"},
                                         {"role": "assistant", "content": text}],
                               finished=True, stop_reason="done"))
    assert out.getvalue().count(text) == 1
    assert "等待模型" in err.getvalue()


def test_partial_text_error_and_completed_resume_fallback(monkeypatch):
    renderer, out, err = setup_renderer(monkeypatch)
    renderer(event("text_delta", text="未结束", message_index=1))
    renderer(event("error", stop_reason="model_error:RuntimeError"))
    renderer(event("run_end", persisted=True, stop_reason="model_error:RuntimeError"))
    assert "未保存为完整消息" in err.getvalue()
    assert out.getvalue() == "未结束\n"
    fresh, out, err = setup_renderer(monkeypatch)
    fresh.finish(AgentState(messages=[{"role": "assistant", "content": "保存的正文"}],
                            finished=True, stop_reason="done"))
    assert out.getvalue().count("保存的正文") == 1


def test_tool_status_timeout_skip_and_output_bounds(monkeypatch):
    for verbose in [False, True]:
        renderer, out, err = setup_renderer(monkeypatch, verbose=verbose)
        content = "头" + "x" * 1000 + "尾"
        renderer(event("tool_start", tool_name="bash", tool_call_id="call", arguments="{}", skipped=False))
        renderer(event("tool_end", tool_name="bash", tool_call_id="call", skipped=False,
                       elapsed=1.2, result=ToolResult(False, content, {"timed_out": True})))
        renderer(event("tool_start", tool_name="edit", tool_call_id="skip", arguments="{}", skipped=True))
        renderer(event("tool_end", tool_name="edit", tool_call_id="skip", result=None))
        shown = err.getvalue()
        assert "工具超时" in shown and "工具跳过" in shown and "工具中断" in shown
        assert (content in shown) == verbose
        assert "头" in shown and "尾" in shown and "1.20s" in shown
        assert out.getvalue() == ""


def test_reasoning_separate_and_controls_visible(monkeypatch):
    renderer, out, err = setup_renderer(monkeypatch)
    renderer(event("reasoning_delta", text="真实推理\x1b[2J", message_index=1))
    renderer(event("text_delta", text="正文", message_index=1))
    renderer(event("message_end"))
    assert out.getvalue() == "正文\n"
    assert "thinking" in err.getvalue() and "真实推理" in err.getvalue()
    assert "\x1b" not in err.getvalue() and "\\x1b" in err.getvalue()


def test_preview_limits_visible_lines_and_preserves_result(monkeypatch):
    renderer, out, err = setup_renderer(monkeypatch)
    for width in (16, 40, 120):
        for content in ("\n".join(str(i) for i in range(50)), "中文" * 1000):
            shown = render.tool_preview(content, width)
            assert len(shown.splitlines()) == 13
            assert "省略" in shown and "--verbose-tools" in shown
            assert shown.startswith(content[:1])
    result = ToolResult(True, "\n".join(str(i) for i in range(50)))
    before = result.to_message()
    renderer(event("tool_end", tool_name="read", tool_call_id="c", skipped=False,
                   elapsed=0.1, result=result))
    assert result.to_message() == before


def test_nonstream_reasoning_and_body_keep_literal_markdown(monkeypatch):
    renderer, out, err = setup_renderer(monkeypatch)
    render.render_state(AgentState(messages=[{"role":"assistant", "content":"```py\nx = 1\n```", "reasoning_content":"thinking\x1b[2J"}],finished=True,stop_reason="done"))
    assert out.getvalue().count("```py\nx = 1\n```") == 1
    assert "thinking" in err.getvalue() and "\x1b" not in err.getvalue()


async def test_live_coalesces_and_flushes_at_pause_end_and_cancel(monkeypatch):
    import asyncio

    out = StringIO()
    monkeypatch.setattr(render, "console", Console(file=out, force_terminal=True, width=80,
                                                  height=12, _environ={"TERM": "xterm"}))
    renderer = render.StreamRenderer("offline")
    renderer(event("text_delta", text="first ", message_index=1))
    assert "first" in out.getvalue()
    renderer(event("text_delta", text="pause ", message_index=1))
    await asyncio.sleep(.1)
    assert "pause" in out.getvalue()
    for i in range(512):
        renderer(event("text_delta", text=f"chunk{i} ", message_index=1))
    renderer(event("message_end"))
    assert "chunk511" in out.getvalue() and renderer._pending_frame is None
    renderer(event("text_delta", text="next ", message_index=2))
    renderer(event("text_delta", text="partial", message_index=2))
    renderer(event("run_end", stop_reason="cancelled", persisted=True))
    assert "cancelled" in out.getvalue() and "partial" in out.getvalue()
    renderer.close()
    assert renderer.transcript.blocks[0]["text"] == "first pause " + "".join(
        f"chunk{i} " for i in range(512))
    assert renderer._pending_frame is None


def test_live_after_approval_does_not_print_previous_segment(monkeypatch):
    out = StringIO()
    monkeypatch.setattr(render, "console", Console(file=out, force_terminal=True, width=80,
                                                  height=24, _environ={"TERM": "xterm"}))
    renderer = render.StreamRenderer("offline")
    renderer(event("text_delta", text="before-approval", message_index=1))
    renderer(event("run_end", stop_reason="requires_approval", persisted=True))
    renderer.close()
    start = out.tell()
    renderer(event("run_start"))
    renderer(event("text_delta", text="after-approval", message_index=3))
    renderer(event("message_end"))
    renderer.close()
    assert "after-approval" in out.getvalue()[start:]
    assert "before-approval" not in out.getvalue()[start:]
