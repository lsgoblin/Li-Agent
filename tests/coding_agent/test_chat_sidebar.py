import asyncio
from types import SimpleNamespace

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from agent_core.tools import ToolResult
from coding_agent.plugins.entry.terminal import new_prompt
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.host.view import PROMPT_CATEGORIES, prompt_breakdown
from coding_agent.host.session.store import SessionStore


class ResizableOutput(DummyOutput):
    size = Size(rows=18, columns=100)

    def get_size(self):
        return self.size


async def test_full_screen_mouse_keyboard_and_independent_viewports(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    output = ResizableOutput()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        prompt = new_prompt(full_screen=True)
        sidebar = prompt._sidebar
        view = prompt._transcript
        for index in range(30):
            view.notice(f"history {index:02}")
            view.tool({"tool_call_id": str(index), "tool_name": "read",
                       "result": ToolResult(True, "output"), "elapsed": 0.05}, ended=True)
        counts = dict.fromkeys(PROMPT_CATEGORIES, 0)
        counts["rules"], counts["tools"] = 20, 80
        sidebar.status = SimpleNamespace(phase="空闲", session="abc", model="test", workspace="/tmp",
            request={"step": 3, "input_estimate": 100, "input_budget": 1000, "context_breakdown": counts},
            request_usage={"cache_read_tokens": 30, "prompt_tokens": 60})

        def frame():
            screen = prompt.app.renderer.last_rendered_screen
            if screen is None:
                return ()
            return tuple("".join(screen.data_buffer[y][x].char for x in range(output.size.columns))
                         for y in range(output.size.rows))

        async def wait_until(predicate):
            async with asyncio.timeout(3):
                while not predicate():
                    await asyncio.sleep(0.01)

        def mouse(button, x, y, tail="M"):
            pipe.send_text(f"\x1b[<{button};{x + 1};{y + 1}{tail}")

        task = asyncio.create_task(prompt.prompt_async(default="草稿"))
        try:
            await wait_until(lambda: any("缓存命中率  50.0%" in row for row in frame()))
            assert any("history 29" in row for row in frame())

            pipe.send_text("\x1b[17~\x1b[5~")  # F6 history focus, PageUp
            await wait_until(lambda: view.top is not None)
            top = view.top
            view.notice("new output while browsing")
            prompt.app.invalidate()
            mouse(0, sidebar.chat_width + 15, 1, "m")
            await wait_until(lambda: sidebar.focused and sidebar.tab == "tools")
            mouse(65, sidebar.chat_width + 4, 3)
            await wait_until(lambda: sidebar.offsets["tools"] > 0)
            offset = sidebar.offsets["tools"]
            assert view.top == top
            assert "50.0%" in frame()[-4]

            metrics_row = next(y for y, row in enumerate(frame()) if "上下文估算" in row)
            mouse(0, sidebar.chat_width + 5, metrics_row, "m")
            await wait_until(lambda: any("输入占用估算" in row for row in frame()))
            assert any("用户与项目规则  20" in row for row in frame())
            pipe.send_text("\x1bOR")  # F3 returns to the previous tab and scroll position.
            await wait_until(lambda: not sidebar.show_context)
            assert sidebar.tab == "tools" and sidebar.offsets["tools"] == offset

            divider = sidebar.chat_width
            mouse(0, divider, 5)
            mouse(32, divider - 8, 5)
            mouse(0, divider - 8, 5, "m")
            await wait_until(lambda: sidebar.width == 42)
            output.size = Size(rows=12, columns=64)
            prompt.app.invalidate()
            await wait_until(lambda: any("F2 打开侧栏" in row for row in frame()))
            pipe.send_text("\x1bOQ")
            await wait_until(lambda: sidebar.focused and any("100 / 1,000 输入预算" in row for row in frame()))
            pipe.send_text("\x1bOQ")
            await wait_until(lambda: not sidebar.visible)
            output.size = Size(rows=18, columns=100)
            prompt.app.invalidate()
            await wait_until(lambda: any("│" in row for row in frame()))
            assert sidebar.width == 42 and view.top == top
            pipe.send_text("\r")
            assert await asyncio.wait_for(task, 3) == "草稿"
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def test_request_breakdown_uses_actual_view_and_pairs_cache_with_attempt(tmp_path):
    sections = [("system", "基础提示"), ("rules", "项目规则"), ("skills", "Skills 目录")]
    messages = [
        {"role": "system", "content": "\n\n".join(text for _, text in sections)},
        {"role": "user", "content": "中文任务"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "r", "function": {"name": "read"}}]},
        {"role": "tool", "content": "工具结果", "tool_call_id": "r"},
    ]
    tools = [{"type": "function", "function": {"name": "read"}}]
    total = CompactPolicy().estimate(messages, tools)
    counts = prompt_breakdown(messages, tools, sections, total)
    assert sum(counts.values()) == total
    assert all(counts[key] > 0 for key in ("rules", "skills", "tools", "conversation", "tool_traffic"))
    transformed = [{**messages[0], "content": "替换后的系统提示"}, *messages[1:]]
    assert prompt_breakdown(transformed, tools, sections, total)["rules"] == 0

    store = SessionStore(tmp_path / "sessions")
    session = store.new_session("task", workspace=tmp_path)
    request = {"step": 1, "model": "test", "input_estimate": total, "input_budget": 1000,
               "max_output_tokens": 100, "max_steps": 6, "message_count": len(messages), "context_breakdown": counts}
    usage = {"prompt_tokens": 100, "completion_tokens": 4, "cache_read_tokens": 50, "cache_write_tokens": None}
    metric = {"model": "test", "purpose": "main", "elapsed": 0.1, "outcome": "tool_calls", "usage": usage}
    with store.claim(session):
        store.record_request(session, request)
        store.record_metrics(session, metric)
        store.record_metrics(session, {**metric, "purpose": "summary", "usage": None})
        assert store.chat_snapshot(session)[1:] == (request, usage)

        store.record_request(session, request)
        assert store.chat_snapshot(session)[1:] == (request, None)
        store.record_metrics(session, {**metric, "outcome": "http_429", "usage": None})
        assert store.chat_snapshot(session)[1:] == (request, None)


def test_idle_status_replays_one_log_version(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions")
    sid = store.new_session("任务", workspace=tmp_path, initial_model="alternate")
    reads = []
    read = store._read

    def count_read(session_id):
        reads.append(session_id)
        return read(session_id)

    monkeypatch.setattr(store, "_read", count_read)
    assert store.chat_status(sid) == ("alternate", str(tmp_path.resolve()), [], None)
    assert reads == [sid]
