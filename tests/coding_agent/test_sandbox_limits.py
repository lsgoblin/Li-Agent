"""独立隔离进程实测 Linux 文件、临时挂载和派生进程上限。"""
import os

import pytest

from coding_agent.plugins.shell import bash
from coding_agent.host.shell import local_bash
from coding_agent.host.shell.bash_options import BashOptions, context_binding, resolve_context


@pytest.mark.parametrize("field", ["sandbox_tmp_bytes", "sandbox_file_bytes", "sandbox_max_processes"])
async def test_host_only_and_bound(field, tmp_path):
    with pytest.raises(ValueError):
        BashOptions(**{field: True})
    with pytest.raises(ValueError):
        BashOptions(**{field: 0})
    opts = BashOptions(**{field: 65536})
    assert field not in bash.BASH.parameters["properties"]
    command = "touch should_not_start"
    root = str(tmp_path)
    plan = await resolve_context(command, root, project_only=True)
    assert context_binding(plan) != context_binding(plan, opts)
    assert not (await bash.execute(command, workspace_root=root, options=opts)).ok
    assert not (tmp_path / "should_not_start").exists()


@pytest.mark.skipif(not local_bash.linux_backend(), reason="requires Linux bubblewrap")
async def test_file_and_tmpfs_hard_limits(tmp_path):
    root = str(tmp_path)
    page = os.sysconf("SC_PAGE_SIZE")
    opts = BashOptions(sandbox_file_bytes=1024, sandbox_tmp_bytes=page)
    args = dict(workspace_root=root, permissions="workspace-write", timeout=5)
    allowed = await bash.execute("printf ok > small", options=opts, **args)
    assert allowed.ok and (tmp_path / "small").read_text() == "ok"
    blocked = await bash.execute("head -c 8192 /dev/zero > limited", options=opts, **args)
    assert not blocked.ok and (tmp_path / "limited").stat().st_size <= 1024
    tmp_only = BashOptions(sandbox_tmp_bytes=page)
    blocked = await bash.execute(f"head -c {page * 2} /dev/zero > /tmp/full", options=tmp_only, **args)
    assert not blocked.ok and "space" in blocked.content.lower()
    larger = await bash.execute("head -c 8192 /dev/zero > normal", **args)
    assert larger.ok and (tmp_path / "normal").stat().st_size == 8192
    misaligned = await bash.execute("touch misaligned", options=BashOptions(sandbox_tmp_bytes=1), **args)
    assert not misaligned.ok and not (tmp_path / "misaligned").exists()


@pytest.mark.skipif(not local_bash.linux_backend(), reason="requires Linux bubblewrap")
async def test_process_limit_applied_only_inside_sandbox(tmp_path):
    import resource

    before = resource.getrlimit(resource.RLIMIT_NPROC)
    probe = """exec /usr/bin/python3 -I -c '
import os, resource
print(resource.getrlimit(resource.RLIMIT_NPROC))
try:
    pid = os.fork()
except BlockingIOError:
    print("refused")
else:
    if not pid:
        os._exit(0)
    os.waitpid(pid, 0)
    print("created")
'"""
    args = dict(workspace_root=str(tmp_path), permissions="workspace-write", timeout=5)
    limited = await bash.execute(probe, options=BashOptions(sandbox_max_processes=1), **args)
    assert limited.ok and "(1, 1)" in limited.content and "refused" in limited.content, limited.content
    normal = await bash.execute(probe, **args)
    assert normal.ok and "created" in normal.content
    assert resource.getrlimit(resource.RLIMIT_NPROC) == before
