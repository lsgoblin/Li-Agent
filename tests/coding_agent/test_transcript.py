"""真实渲染与键盘边界；不冒充模型验收。"""
from io import StringIO
from types import SimpleNamespace
import asyncio

from rich.console import Console
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from coding_agent.cli.transcript import Transcript
from coding_agent.cli.render import StreamRenderer, console
from coding_agent.cli.chat import new_prompt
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


async def test_ctrl_o_toggles_tool_block_before_commit():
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


