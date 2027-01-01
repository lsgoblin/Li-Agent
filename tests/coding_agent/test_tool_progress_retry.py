"""Local fault boundaries; real model acceptance is recorded separately."""
import asyncio
from pathlib import Path
import pytest
from rich.text import Text
from agent_ai.types import StreamEvent
from agent_core.loop import run
from agent_core.tools import ToolRegistry
from coding_agent.plugins.shell.bash import execute
from coding_agent.host.console.transcript import Transcript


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


async def test_retry_recovers_and_counts_one_step():
    attempts, events = [], []
    async def stream(messages, schemas):
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError()
        yield StreamEvent(kind="text_delta", text="ok")
        yield StreamEvent(kind="done", finish_reason="stop")
    state = await run("task", stream=stream, tools=ToolRegistry(), max_retries=2,
                      retry_base_delay=0, on_event=events.append)
    assert state.finished and state.step == 1 and len(attempts) == 2
    assert [e.kind for e in events].count("retry_wait") == 1
    assert [e.sequence for e in events] == list(range(1,len(events)+1))


@pytest.mark.parametrize("partial,limit,status,expected", [(True,2,None,1),(False,2,None,3),(False,2,401,1)])
async def test_retry_limits_partial_and_auth(partial, limit, status, expected):
    attempts = []
    class Failure(TimeoutError):
        pass
    async def stream(messages, schemas):
        attempts.append(1)
        if partial:
            yield StreamEvent(kind="text_delta", text="partial")
        error = Failure()
        if status:
            # A non-transient HTTP error must win over exception inheritance.
            error = RuntimeError()
            error.status_code = status
        raise error
    state = await run("task",stream=stream,tools=ToolRegistry(),max_retries=limit,retry_base_delay=0)
    assert not state.finished and len(attempts) == expected
    assert len(state.messages) == 1


async def test_retry_wait_can_be_cancelled():
    waiting = asyncio.Event()
    events = []
    async def stream(messages, schemas):
        raise TimeoutError()
        yield
    def observe(event):
        events.append(event)
        if event.kind == "retry_wait":waiting.set()
    task = asyncio.create_task(run("task", stream=stream,tools=ToolRegistry(),max_retries=2,on_event=observe))
    await asyncio.wait_for(waiting.wait(),2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    assert events[-1].data["stop_reason"] == "cancelled"
    assert any(e.kind == "retry_end" and e.data["outcome"] == "重试已取消" for e in events)


async def test_failed_bash_log_paths_do_not_hide_no_progress(tmp_path):
    from coding_agent.host.tool_registry import build_default_registry
    async def stream(messages, schemas):
        yield StreamEvent(kind="tool_call",tool_call_id="c",tool_name="bash",tool_args_raw='{"command":"printf error; exit 1"}')
        yield StreamEvent(kind="done",finish_reason="tool_calls")
    state=await run("task",stream=stream,tools=build_default_registry(str(tmp_path)),max_steps=4,no_progress_limit=2)
    assert state.stop_reason=="no_progress" and state.step==2


async def test_output_observer_failure_does_not_repeat_or_stop_process(tmp_path):
    def broken(result):raise RuntimeError("observer failed")
    result=await execute("printf once > marker.txt; sleep 0.2",workspace_root=str(tmp_path),on_update=broken)
    assert result.ok and (tmp_path/"marker.txt").read_text()=="once"


async def test_retry_after_completed_tool_and_broken_display_keeps_request_step(tmp_path,monkeypatch):
    from coding_agent.host import runtime as app
    from coding_agent.host.config import Config
    from coding_agent.host.session.store import SessionStore
    attempts=[]
    async def stream(messages, schemas, **kwargs):
        attempts.append(1)
        if len(attempts)==1:
            yield StreamEvent(kind="tool_call",tool_call_id="once",tool_name="bash",tool_args_raw='{"command":"printf once >> marker.txt"}')
            yield StreamEvent(kind="done",finish_reason="tool_calls")
        elif len(attempts)==2:
            raise TimeoutError()
        else:
            yield StreamEvent(kind="text_delta",text="done")
            yield StreamEvent(kind="done",finish_reason="stop")
    def broken(event):raise RuntimeError("display")
    monkeypatch.setattr(app.requests, "stream_chat", stream)
    store=SessionStore(tmp_path/"sessions")
    config=Config(api_key="unused",base_url="http://127.0.0.1:1",model="test",workspace=str(tmp_path),use_summary=False)
    state=await app.run_task("task",config,store=store,on_event=broken)
    assert state.finished and state.step==2 and len(attempts)==3
    assert (tmp_path/"marker.txt").read_text()=="once"
    assert store.last_request(state.session_id)["step"]==2
    assert [m["outcome"] for m in store.metrics(state.session_id)]==["tool_calls","TimeoutError","stop"]
