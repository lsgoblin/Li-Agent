import hashlib

import pytest

from coding_agent.core.tools import build_default_registry
from coding_agent.core.tools import edit as edit_module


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

    monkeypatch.setattr(edit_module.os, "replace", fail_replace)
    result = await edit.execute(
        "sample.py", "x = 1", "x = 2"
    )

    assert not result.ok
    assert file.read_bytes() == b"x = 1"
    assert {path.name for path in tmp_path.iterdir()} == {
        "sample.py"
    }