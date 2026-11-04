"""渲染通知的纯本地检查；不作为模型能力验收。"""

from io import StringIO

from rich.console import Console

from agent_core.events import RunEvent
from agent_core.state import AgentState
from agent_core.tools import ToolResult
from coding_agent.cli import render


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
