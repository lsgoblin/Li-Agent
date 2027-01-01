"""真实响应结束前已显示正文，最终汇总不重复正文。"""

import asyncio
from dataclasses import replace
from io import StringIO

from rich.console import Console

from coding_agent.host.runtime import run_task
from coding_agent.host.console import render


async def test_live_renderer_displays_before_complete_response(api_config, tmp_path, monkeypatch):
    out, err = StringIO(), StringIO()
    monkeypatch.setattr(render, "console", Console(file=out, width=120))
    monkeypatch.setattr(render, "status_console", Console(file=err, width=120))
    renderer = render.StreamRenderer(api_config.model)
    seen = []
    text = []
    visible_before_end = []

    def observe(event):
        renderer(event)
        if event.kind == "text_delta":
            text.append(event.data["text"])
            visible_before_end.append("message_end" not in seen and "".join(text) in out.getvalue())
        seen.append(event.kind)

    async with asyncio.timeout(120):
        state = await run_task("Do not use tools. Reply exactly: 中文 [red]STREAM-CHECK[/red] :smile:",
                               replace(api_config, workspace=str(tmp_path), use_summary=False), on_event=observe)
    assert state.finished
    renderer.finish(state)
    content = state.messages[-1]["content"]
    assert visible_before_end and all(visible_before_end)
    assert "".join(text) == content and out.getvalue().count(content) == 1
    assert "[等待模型]" in err.getvalue() and "[运行结束]" in err.getvalue()
