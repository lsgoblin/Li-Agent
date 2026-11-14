"""Local fault boundaries; real model acceptance is recorded separately."""


import asyncio


from pathlib import Path


import pytest


from rich.text import Text


from agent_ai.types import StreamEvent


from agent_core.loop import run


from agent_core.tools import ToolRegistry


from coding_agent.core.tools.bash import execute


from coding_agent.cli.transcript import Transcript


async def test_process_updates_before_exit_and_retains_middle():
    updates = []
    first = asyncio.Event()
    async def observe(result):
        updates.append(result.content)
        if "FIRST" in result.content:
            first.set()
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        task = asyncio.create_task(execute("printf FIRST; sleep 1; printf '中间' >&2; printf '%090000d' 0; printf LAST", workspace_root=root, on_update=observe))
        await asyncio.wait_for(first.wait(), 3)
        assert not task.done()
        result = await task
        assert result.ok and result.meta["truncation"]["truncated"]
        raw = Path(result.meta["full_output_path"]).read_bytes()
        assert raw.startswith(b"FIRST") and raw.endswith(b"LAST")
        assert "中间".encode("utf-8") in raw
        assert len(raw) == 90015


@pytest.mark.parametrize("width", [40, 80])
def test_expanded_parameters_keep_middle_and_source(width):
    args = "HEAD" + "x" * 500 + "MIDDLE标记" + "y" * 500 + "TAIL"
    view = Transcript()
    view.tool(dict(tool_call_id="a", tool_name="bash", arguments=args))
    view.toggle_tool()
    rendered = "".join(Text.from_ansi(line).plain for line in view.ansi_lines(width))
    assert all(t in rendered for t in ("HEAD", "MIDDLE标记", "TAIL"))
    assert view.blocks[0]["arguments"] == args


async def test_failed_bash_log_paths_do_not_hide_no_progress(tmp_path):
    from coding_agent.core.tools import build_default_registry
    async def stream(messages, schemas):
        yield StreamEvent(kind="tool_call",tool_call_id="c",tool_name="bash",tool_args_raw='{"command":"printf error; exit 1"}')
        yield StreamEvent(kind="done",finish_reason="tool_calls")
    state=await run("task",stream=stream,tools=build_default_registry(str(tmp_path)),max_steps=4,no_progress_limit=2)
    assert state.stop_reason=="no_progress" and state.step==2


async def test_output_observer_failure_does_not_repeat_or_stop_process(tmp_path):
    def broken(result):raise RuntimeError("observer failed")
    result=await execute("printf once > marker.txt; sleep 0.2",workspace_root=str(tmp_path),on_update=broken)
    assert result.ok and (tmp_path/"marker.txt").read_text()=="once"
