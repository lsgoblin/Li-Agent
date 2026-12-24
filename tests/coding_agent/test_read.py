import pytest

from coding_agent.harness.tool_registry import build_default_registry


async def test_read_returns_numbered_range(tmp_path):
    file = tmp_path / "sample.txt"
    file.write_text(
        "第一行\n第二行\n第三行\n第四行\n",
        encoding="utf-8",
    )

    registry = build_default_registry(str(tmp_path))
    read = registry.get("read")

    result = await read.execute(
        path="sample.txt",
        offset=2,
        limit=2,
    )

    assert result.ok
    assert result.content == (
        "2: 第二行\n"
        "3: 第三行\n"
        "（后续还有 1 行未显示）"
    )
    assert result.meta["total_lines"] == 4


@pytest.mark.parametrize(
    "path,args,error",
    [
        ("missing.txt", {}, "文件不存在"),
        ("../outside.txt", {}, "路径不在"),
        ("sample.txt", {"offset": 0}, "正整数"),
        ("sample.txt", {"limit": 0}, "正整数"),
    ],
)
async def test_read_reports_errors(tmp_path, path, args, error):
    registry = build_default_registry(str(tmp_path))

    result = await registry.get("read").execute(path, **args)

    assert not result.ok
    assert error in result.content


@pytest.mark.parametrize("data", [b"\x00\x01", b"\xff\xfe"])
async def test_read_rejects_binary_or_non_utf8(tmp_path, data):
    (tmp_path / "binary.bin").write_bytes(data)
    registry = build_default_registry(str(tmp_path))

    result = await registry.get("read").execute("binary.bin")

    assert not result.ok