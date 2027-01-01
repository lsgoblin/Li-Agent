import asyncio
from types import SimpleNamespace

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.text import Text

from agent_core.events import RunEvent
from coding_agent.plugins.entry.terminal import new_prompt
from coding_agent.host.console.render import StreamRenderer
from coding_agent.plugins.filesystem.edit import execute


def record_edit(renderer, call_id, result):
    data = {"tool_name": "edit", "tool_call_id": call_id, "skipped": False}
    renderer(RunEvent("tool_start", "run", 1, "session", 1, data))
    renderer(RunEvent("tool_end", "run", 1, "session", 1, {**data, "result": result, "elapsed": 0.1}))


async def wait_until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.01)


def screen_text(prompt, columns, rows):
    screen = prompt.app.renderer.last_rendered_screen
    if screen is None:
        return ""
    return "\n".join(
        "".join(screen.data_buffer[y][x].char for x in range(columns))
        for y in range(rows)
    )


async def test_diff_records_actual_hunks_and_later_edits_independently(tmp_path):
    path = tmp_path / "receipt.py"
    before = "".join(f"value_{n} = {n}\r\n" for n in range(1, 31))
    after = before.replace("value_2 = 2\r\n", "value_2 = 20\r\nextra = 10\r\n").replace("value_26 = 26\r\n", "")
    path.write_bytes(before.encode())

    first = await execute("receipt.py", before, after, workspace_root=str(tmp_path))
    assert first.ok and path.read_bytes() == after.encode()
    diff = first.meta["edit_diff"]
    assert (diff["path"], diff["added"], diff["removed"]) == ("receipt.py", 2, 2)
    assert [row[3] for row in diff["rows"] if row[0] == "@"] == ["@@ -1,5 +1,6 @@", "@@ -23,7 +24,6 @@"]
    assert ["-", 2, None, "value_2 = 2"] in diff["rows"]
    assert ["+", None, 3, "extra = 10"] in diff["rows"]
    assert [" ", 27, 27, "value_27 = 27"] in diff["rows"]
    assert "edit_diff" not in first.to_message()

    second = await execute("receipt.py", "extra = 10", "extra = 11", workspace_root=str(tmp_path))
    assert second.ok
    assert ["-", 3, None, "extra = 10"] in second.meta["edit_diff"]["rows"]
    assert ["+", None, 3, "extra = 11"] in second.meta["edit_diff"]["rows"]
    assert ["+", None, 3, "extra = 10"] in first.meta["edit_diff"]["rows"]


async def test_diff_cards_handle_keys_resize_and_preserve_input(monkeypatch, tmp_path):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR", raising=False)

    class ResizableOutput(DummyOutput):
        size = Size(rows=22, columns=100)

        def get_size(self):
            return self.size

    long_code = "a" * 60 + "最终列"
    before = "".join(f"item_{n}\n" for n in range(1, 63))
    after = before.replace("item_2\n", long_code + "\n")
    for n in (16, 32, 48, 60):
        after = after.replace(f"item_{n}\n", f"new_{n}\n")
    (tmp_path / "receipt.py").write_text(before)
    (tmp_path / "rates.py").write_text("tax = 1\n")
    first = await execute("receipt.py", before, after, workspace_root=str(tmp_path))
    second = await execute("rates.py", "tax = 1", "tax = 2", workspace_root=str(tmp_path))

    output = ResizableOutput()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        prompt = new_prompt()
        view = prompt._transcript
        renderer = StreamRenderer("test", chat_status=SimpleNamespace(transcript=view, observe=lambda event: None))
        record_edit(renderer, "one", first)
        record_edit(renderer, "two", second)
        compact = "\n".join(Text.from_ansi(line).plain for line in view.ansi_lines(100))
        assert all(label in compact for label in ("▸ edit  receipt.py", "+5 −5", "▸ edit  rates.py", "+1 −1"))
        assert "tax = 2" not in compact and long_code not in compact

        def screen():
            return screen_text(prompt, output.size.columns, output.size.rows)

        task = asyncio.create_task(prompt.prompt_async(default="已有草稿"))
        await wait_until(lambda: "已有草稿" in screen())
        pipe.send_text("\x1bOS")
        await wait_until(lambda: view.review_index == 1)
        assert prompt.layout.current_control is prompt._transcript_control
        pipe.send_text("\r")
        await wait_until(lambda: "tax = 2" in screen())
        assert "tax = 1" in screen() and not task.done()
        pipe.send_text("\r\t")
        await wait_until(lambda: view.review_index == 0 and "▸ edit  receipt.py" in screen())
        pipe.send_text("\r")
        await wait_until(lambda: "@@ -1," in screen() and "行 1–" in screen())

        output.size = Size(rows=16, columns=40)
        prompt.app.invalidate()
        await wait_until(lambda: "最终列" not in screen())
        pipe.send_text("\x1b[C" * 20)
        await wait_until(lambda: "最终列" in screen() and "列 " in screen())
        await wait_until(lambda: view.blocks[0]["diff"].left > 0)
        pipe.send_text("\x1b[D" * 20 + "\x1b[6~" * 10)
        await wait_until(lambda: "new_60" in screen())
        assert "▾ edit  receipt.py" in screen()
        pipe.send_text("\x1b[5~" * 10)
        await wait_until(lambda: "@@ -1," in screen() and "行 1–" in screen())

        pipe.send_text("\r\x1b")
        await wait_until(lambda: view.review_index is None)
        assert prompt.default_buffer.text == "已有草稿"
        pipe.send_text("\r")
        assert await asyncio.wait_for(task, 4) == "已有草稿"

        view.commit()
        followup = asyncio.create_task(prompt.prompt_async(default="继续对话"))
        await wait_until(lambda: "继续对话" in screen() and "rates.py" not in screen())
        pipe.send_text("\x1bOS")
        await wait_until(lambda: view.review_index == 1 and "rates.py" in screen())
        pipe.send_text("\x1b")
        await wait_until(lambda: view.review_index is None)
        pipe.send_text("\r")
        assert await asyncio.wait_for(followup, 4) == "继续对话"

    assert (tmp_path / "receipt.py").read_text() == after
    assert (tmp_path / "rates.py").read_text() == "tax = 2\n"
