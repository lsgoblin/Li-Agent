import os
import stat
from dataclasses import replace

import pytest

from coding_agent.host.runtime import run_task
from coding_agent.host.session.store import SessionStore
from coding_agent.host.tool_registry import build_default_registry


async def test_write_creates_parents_and_replaces_complete_utf8_content(tmp_path):
    write = build_default_registry(str(tmp_path)).get("write")
    path = tmp_path / "pkg" / "nested" / "module.py"
    content = "# 中文\nvalue = 42\n"
    result = await write.execute("pkg/nested/module.py", content)
    assert result.ok
    assert result.meta["bytes_written"] == len(content.encode("utf-8"))
    assert path.read_bytes() == content.encode("utf-8")
    assert (await write.execute(str(path), "")).ok
    assert path.read_bytes() == b""


async def test_write_rejects_outside_workspace_and_non_file_target(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    write = build_default_registry(str(repo)).get("write")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"original")
    assert not (await write.execute("../outside.txt", "replace")).ok
    assert not (await write.execute("../unwanted/file.txt", "create")).ok
    assert not (await write.execute(".", "directory")).ok
    assert outside.read_bytes() == b"original"
    assert not (tmp_path / "unwanted").exists()


@pytest.mark.parametrize("read_only", [False, True], ids=["writable", "read-only"])
async def test_write_replace_failure_preserves_original_and_cleans_temp(
    tmp_path, monkeypatch, read_only
):
    path = tmp_path / "file.txt"
    path.write_bytes(b"original")
    if read_only:
        path.chmod(stat.S_IREAD)
    original_mode = stat.S_IMODE(path.stat().st_mode)

    def reject_replace(source, target):
        raise OSError("simulated replacement failure")

    monkeypatch.setattr(os, "replace", reject_replace)
    write = build_default_registry(str(tmp_path)).get("write")
    result = await write.execute(path.name, "new")
    assert not result.ok
    assert "simulated replacement failure" in result.content
    assert path.read_bytes() == b"original"
    assert stat.S_IMODE(path.stat().st_mode) == original_mode
    assert set(tmp_path.iterdir()) == {path}


async def test_live_run_creates_module_with_write(api_config, tmp_path):
    config = replace(api_config, workspace=str(tmp_path), max_steps=6, use_summary=False)
    store = SessionStore(config.session_dir)
    pending_at_start = []

    def observe(event):
        if event.kind == "tool_start" and event.data["tool_name"] == "write":
            pending_at_start.append(store.pending(event.session_id))

    state = await run_task(
        "Use the write tool to create pkg/answer.py with exactly these two lines and a final newline:\n"
        "def answer():\n    return 42\n"
        "Use no other tool and stop after the write succeeds.",
        config, store=store, on_event=observe,
    )
    assert state.finished
    path = tmp_path / "pkg" / "answer.py"
    assert path.read_bytes() == b"def answer():\n    return 42\n"
    namespace = {}
    exec(compile(path.read_bytes(), str(path), "exec"), namespace)
    assert namespace["answer"]() == 42
    assert pending_at_start and all(record is not None for record in pending_at_start)
    assert store.pending(state.session_id) is None
    assert store.load(state.session_id).finished
