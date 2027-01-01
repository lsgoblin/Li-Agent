"""真实渲染与键盘边界；不冒充模型验收。"""
from io import StringIO
from types import SimpleNamespace
import asyncio

import pytest
from rich.console import Console
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from coding_agent.host.console.transcript import Transcript
from coding_agent.host.console.render import StreamRenderer, console
from coding_agent.plugins.entry.terminal import new_prompt
from agent_core.events import RunEvent
from agent_core.tools import ToolResult


def test_markdown_styles_and_tool_update_toggle_resize(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    view = Transcript()
    source = "# 标题\n\n**重点** `code`\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```python\nprint(1)\n```"
    for part in (source[:20],source[20:]):
        view.delta("text_delta",part,1)
    view.delta("reasoning_delta","真实 reasoning",1)
    data = dict(tool_call_id="c1",tool_name="bash",arguments="echo test",skipped=False)
    view.tool(data)
    assert len([b for b in view.blocks if b["kind"]=="tool"])==1
    view.tool(dict(data,result=ToolResult(True,"\n".join(f"line {i}" for i in range(60))),elapsed=0.2),ended=True)
    assert len([b for b in view.blocks if b["kind"]=="tool"])==1
    raw = "\n".join(view.ansi_lines(80))
    assert "**重点**" not in raw and "```python" not in raw
    assert "48;2;" in raw
    assert "\x1b[" in raw and "省略" in raw and "运行中" not in raw
    view.toggle_tool()
    raw = "\n".join(view.ansi_lines(80))
    assert "line 20" in raw and "省略" not in raw
    assert view.blocks[0]["text"]==source
    for width in (20,40,100):
        assert view.ansi_lines(width)
        for line in view.ansi_lines(width):
            from rich.text import Text
            assert Text.from_ansi(line).cell_len <= width


def test_inline_code_uses_terminal_background_in_live_and_saved_output(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    view = Transcript()
    view.delta("text_delta", "普通正文 `style.css` 普通正文", 1)

    live_line = next(line for line in view.ansi_lines(80) if "style.css" in line)
    assert "\x1b[1;36mstyle.css\x1b[0m" in live_line

    saved = next(segment for segment in console.render(view.renderable(80))
                 if segment.text == "style.css")
    assert saved.style.bold and saved.style.color.name == "cyan"
    assert saved.style.bgcolor is None


async def test_control_o_and_page_keys_preserve_draft():
    with create_pipe_input() as pipe, create_app_session(input=pipe,output=DummyOutput()):
        prompt=new_prompt()
        view=prompt._transcript
        view.tool(dict(tool_call_id="c",tool_name="read",arguments="a",skipped=False))
        task=asyncio.create_task(prompt.prompt_async())
        pipe.send_text("中文草稿")
        await asyncio.sleep(0.1)
        pipe.send_text("\x0f")
        await asyncio.sleep(0.1)
        assert view.blocks[-1]["expanded"]
        pipe.send_text("\x1b[5~")
        await asyncio.sleep(0.1)
        pipe.send_text("\r")
        assert await asyncio.wait_for(task,3)=="中文草稿"


def test_visual_renderer_stores_one_message_and_keeps_result():
    view=Transcript()
    renderer=StreamRenderer("test",chat_status=SimpleNamespace(transcript=view,observe=lambda e:None))
    def event(kind,**data):return RunEvent(kind,"r",1,"s",1,data)
    for text in ("**bo","ld**"):
        renderer(event("text_delta",text=text,message_index=1))
    renderer(event("message_end"))
    result=ToolResult(False,"ERROR\x1b[2J",{"timed_out":True})
    original=result.to_message()
    renderer(event("tool_start",tool_call_id="c",tool_name="bash",arguments="echo",skipped=False))
    renderer(event("tool_end",tool_call_id="c",tool_name="bash",result=result,elapsed=1,skipped=False))
    assert len(view.blocks)==2 and view.blocks[0]["text"]=="**bold**"
    assert view.blocks[1]["status"]=="超时" and result.to_message()==original
    assert "\x1b[2J" not in "\n".join(view.ansi_lines(80))


async def test_small_vt_terminal_keeps_message_and_input_visible():
    from prompt_toolkit.output.vt100 import Vt100_Output
    from prompt_toolkit.data_structures import Size
    stream=StringIO()
    output=Vt100_Output(stream,lambda:Size(rows=24,columns=40),term="xterm-256color",enable_cpr=False)
    with create_pipe_input() as pipe, create_app_session(input=pipe,output=output):
        prompt=new_prompt()
        prompt._transcript.delta("text_delta","# 标题\n\n**正文**\n"*20,1)
        prompt.bottom_toolbar="状态栏"
        task=asyncio.create_task(prompt.prompt_async())
        await asyncio.sleep(0.15)
        pipe.send_text("草稿\r")
        assert await asyncio.wait_for(task,3)=="草稿"
    assert "Window too small" not in stream.getvalue()
    assert "你 >" in stream.getvalue()


def test_ask_is_presented_as_pending_instead_of_failed():
    view=Transcript()
    view.tool(dict(tool_call_id="ask",tool_name="bash",arguments="echo",skipped=False))
    view.tool(dict(tool_call_id="ask",tool_name="bash",skipped=False,elapsed=0,
        result=ToolResult(False,"需要审批",{"requires_approval":True})),ended=True)
    assert view.blocks[0]["status"] == "待审批·未执行"


def test_commit_keeps_only_current_turn_in_layout():
    view=Transcript(interactive=True)
    view.notice("第一轮")
    view.tool(dict(tool_call_id="c",tool_name="bash",arguments="echo",skipped=False,
        result=ToolResult(True,"out"),elapsed=0.1),ended=True)
    assert len(view.visible_blocks())==2
    assert "第一轮" in "\n".join(view.ansi_lines(80))
    view.commit()
    assert view.visible_blocks()==[]
    assert view.ansi_lines(80)==[]
    view.notice("第二轮")
    rendered="\n".join(view.ansi_lines(80))
    assert "第二轮" in rendered and "第一轮" not in rendered


def test_committed_tool_block_is_not_toggled_in_layout():
    view=Transcript(interactive=True)
    view.tool(dict(tool_call_id="x",tool_name="bash",arguments="echo",skipped=False))
    view.toggle_tool()
    assert view.blocks[0]["expanded"] is True
    view.commit()
    view.toggle_tool()
    assert view.blocks[0]["expanded"] is True
    assert view.visible_blocks()==[]


async def test_ctrl_o_toggles_tool_block_before_commit(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt=new_prompt()
        view=prompt._transcript
        view.tool(dict(tool_call_id="c",tool_name="bash",arguments="echo",skipped=False,
            result=ToolResult(True,"\n".join(f"line-{i}" for i in range(1,40))),elapsed=0.2),ended=True)
        task=asyncio.create_task(prompt.prompt_async())
        await asyncio.sleep(0.2)
        pipe.send_text("\x0f")
        await asyncio.sleep(0.2)
        prompt.app.exit()
        await asyncio.wait_for(task,3)
        assert view.visible_blocks()
        assert view.blocks[0]["expanded"] is True
        view.commit()
        assert view.visible_blocks()==[]


@pytest.mark.parametrize("full_screen", [False, True])
async def test_double_click_toggles_only_the_target_tool(monkeypatch, full_screen):
    monkeypatch.setenv("TERM", "xterm-256color")

    class Terminal(DummyOutput):
        def get_size(self):
            return Size(rows=52, columns=102)

        def get_rows_below_cursor_position(self):
            return self.get_size().rows

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=Terminal()):
        prompt = new_prompt(full_screen=full_screen)
        view = prompt._transcript
        first = dict(tool_call_id="first", tool_name="read", arguments="first.txt")
        second = dict(tool_call_id="second", tool_name="read", arguments="second.txt")
        view.tool(first)
        view.tool(second)
        one, two = view.blocks

        async def wait_for(predicate):
            async with asyncio.timeout(3):
                while not predicate():
                    await asyncio.sleep(0.01)

        def frame():
            screen = prompt.app.renderer.last_rendered_screen
            if screen is None:
                return []
            return ["".join(screen.data_buffer[y][x].char for x in range(100)) for y in range(screen.height)]

        def click(label, count=1):
            row = next(y for y, text in enumerate(frame(), 1) if label in text)
            pipe.send_text((f"\x1b[<0;4;{row}M\x1b[<0;4;{row}m") * count)

        def seen(text):
            return any(text in row for row in frame())

        async def stop_prompt():
            if full_screen:
                pipe.send_text("\x1b")
                await wait_for(lambda: prompt.layout.current_control is not prompt._transcript_control)
            pipe.send_text("\r")
            assert await asyncio.wait_for(task, 3) == "保留草稿"

        task = asyncio.create_task(prompt.prompt_async(default="保留草稿"))
        try:
            await wait_for(lambda: seen("second.txt"))
            click("second.txt")
            click("first.txt")
            await wait_for(lambda: prompt._transcript_control.last_click is not None
                           and prompt._transcript_control.last_click[0] is one)
            assert not one["expanded"] and not two["expanded"]
            click("first.txt")
            await wait_for(lambda: one["expanded"] and seen("first.txt"))
            assert not two["expanded"]

            for call in (first, second):
                lines = "\n".join(f"{call['tool_call_id']}-line-{i:02d}" for i in range(19))
                view.tool({**call, "result": ToolResult(True, lines)}, ended=True)
            prompt.app.invalidate()
            await wait_for(lambda: seen("first-line-10") and seen("second.txt"))
            assert not seen("second-line-10")
            await stop_prompt()

            view.delta("text_delta", "最终答复" + "正文" * 325, 3)
            if full_screen:
                view.freeze_history()
            else:
                output = StringIO()
                Console(file=output, width=102).print(view.renderable(102, interactive_cards=False))
                history = output.getvalue()
                assert history.count("first.txt") == history.count("second.txt") == 1
                assert history.index("second.txt") < history.index("最终答复")
                view.commit()
                assert not view.has_visible_content() and not view.has_live_tools()
            task = asyncio.create_task(prompt.prompt_async(default="保留草稿"))
            if not full_screen:
                await wait_for(lambda: seen("保留草稿"))
                assert not seen("first.txt") and not seen("second.txt")
                pipe.send_text("\x1b[18~\x1b[5~")  # F7，再向上翻页
            await wait_for(lambda: seen("first.txt") and seen("second.txt"))
            click("first.txt", 2)
            await wait_for(lambda: not one["expanded"] and not seen("first-line-10"))
            click("second.txt", 2)
            await wait_for(lambda: two["expanded"] and seen("second-line-10"))
            assert not one["expanded"]
            click("second.txt", 2)
            await wait_for(lambda: not two["expanded"] and not seen("second-line-10"))
            if not full_screen:
                pipe.send_text("\x1b[18~")
                await wait_for(lambda: not view.show_history and not seen("second.txt"))
            await stop_prompt()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def test_normal_chat_history_opens_saved_tool_and_preserves_draft(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        view = prompt._transcript
        calls = [{"id": "saved", "function": {"name": "bash", "arguments": "printf 'old data'"}}]
        view.restore_history([
            {"role": "assistant", "tool_calls": calls},
            {"role": "tool", "tool_call_id": "saved", "content": "\n".join(f"old-{i:02d}" for i in range(19))},
        ])
        view.commit()
        assert not view.has_visible_content()
        task = asyncio.create_task(prompt.prompt_async(default="待发送"))

        async def wait_for_row(label):
            async with asyncio.timeout(3):
                while True:
                    if screen := prompt.app.renderer.last_rendered_screen:
                        for y in range(screen.height):
                            row = "".join(screen.data_buffer[y][x].char for x in range(80))
                            if label in row:
                                return y + 1
                    await asyncio.sleep(0.01)

        try:
            await wait_for_row("待发送")
            pipe.send_text("\x1b[18~")  # F7
            row = await wait_for_row("printf 'old data'")
            assert view.show_history and prompt.layout.current_control is prompt._transcript_control
            pipe.send_text(f"\x1b[<0;4;{row}M\x1b[<0;4;{row}m" * 2)
            await wait_for_row("old-10")
            assert view.blocks[0]["expanded"]
            pipe.send_text("\x1b")
            async with asyncio.timeout(3):
                while view.show_history:
                    await asyncio.sleep(0.01)
            assert not view.has_visible_content()
            pipe.send_text("\r")
            assert await asyncio.wait_for(task, 3) == "待发送"
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


