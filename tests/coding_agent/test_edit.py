import asyncio
import hashlib
import threading

import pytest

from coding_agent.harness.tool_registry import build_default_registry
from coding_agent.plugins.filesystem import edit as edit_module


async def test_edit_cancel_waits_for_active_write(tmp_path, monkeypatch):
    path = tmp_path / "sample.py"
    path.write_text("before", encoding="utf-8")
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    original = edit_module._edit_text

    def delayed_edit(*args):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(edit_module, "_edit_text", delayed_edit)
    edit = build_default_registry(str(tmp_path)).get("edit")
    task = asyncio.create_task(edit.execute("sample.py", "before", "after"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert path.read_text(encoding="utf-8") == "before"
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert path.read_text(encoding="utf-8") == "after"


@pytest.mark.parametrize(
    "newline,bom",
    [
        (b"\n", b""),
        (b"\r\n", b""),
        (b"\r\n", b"\xef\xbb\xbf"),
    ],
)
async def test_edit_replaces_unique_text(tmp_path, newline, bom):
    file = tmp_path / "sample.py"
    before = bom + b"a = 1" + newline + b"b = 2" + newline
    file.write_bytes(before)

    edit = build_default_registry(str(tmp_path)).get("edit")

    result = await edit.execute(
        "sample.py",
        old_string="a = 1\nb = 2",
        new_string="a = 3\nb = 4",
    )

    expected = bom + b"a = 3" + newline + b"b = 4" + newline

    assert result.ok
    assert file.read_bytes() == expected
    assert result.meta["before_sha256"] == (
        hashlib.sha256(before).hexdigest()
    )
    assert result.meta["after_sha256"] == (
        hashlib.sha256(expected).hexdigest()
    )


@pytest.mark.parametrize(
    "content,old,new,error",
    [
        (b"a = 1\n", "a = 9", "a = 2", "未找到"),
        (b"x = 1\nx = 1\n", "x = 1", "x = 2", "多次"),
        (b"aaa", "aa", "b", "多次"),
        (b"a = 1\n", "", "a = 2", "非空"),
        (b"a = 1\n", "a = 1", "a = 1", "相同"),
        (b"\x00\x01", "a", "b", "二进制"),
        (b"\xff\xfe", "a", "b", "UTF-8"),
    ],
)
async def test_edit_rejection_keeps_original(
    tmp_path, content, old, new, error
):
    file = tmp_path / "sample.py"
    file.write_bytes(content)

    edit = build_default_registry(str(tmp_path)).get("edit")
    result = await edit.execute("sample.py", old, new)

    assert not result.ok
    assert error in result.content
    assert file.read_bytes() == content


async def test_edit_rejects_outside_workspace(tmp_path):
    workspace = tmp_path / "repo"
    workspace.mkdir()

    outside = tmp_path / "outside.py"
    outside.write_bytes(b"x = 1")

    edit = build_default_registry(str(workspace)).get("edit")
    result = await edit.execute(
        "../outside.py", "x = 1", "x = 2"
    )

    assert not result.ok
    assert "路径不在" in result.content
    assert outside.read_bytes() == b"x = 1"


async def test_edit_write_failure_keeps_original(
    tmp_path, monkeypatch
):
    file = tmp_path / "sample.py"
    file.write_bytes(b"x = 1")

    edit = build_default_registry(str(tmp_path)).get("edit")

    def fail_replace(source, destination):
        raise OSError("模拟写回失败")

    from coding_agent.core import file_access
    monkeypatch.setattr(file_access.os, "replace", fail_replace)
    result = await edit.execute(
        "sample.py", "x = 1", "x = 2"
    )

    assert not result.ok
    assert file.read_bytes() == b"x = 1"
    assert {path.name for path in tmp_path.iterdir()} == {
        "sample.py"
    }
