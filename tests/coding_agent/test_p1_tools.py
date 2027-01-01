"""Local tool scope and prompt-only reduction checks."""
from copy import deepcopy
import json
from pathlib import Path
import shlex
import sys

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext
from coding_agent.host.view import group_messages
from coding_agent.host.safety import project_only
from coding_agent.host.shell.local_bash import linux_backend
from coding_agent.host.session.store import SessionStore
from coding_agent.host.tool_registry import build_default_registry
from coding_agent.plugins.shell.bash import execute


async def test_log_and_reread(tmp_path):
    tools = build_default_registry(str(tmp_path))
    msgs = [{"role": "user", "content": "check error"}]

    def add(name, args, content):
        key = f"call-{len(msgs)}"
        msgs.extend([{"role": "assistant", "content": None, "tool_calls": [
            {"id": key, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
            {"role": "tool", "tool_call_id": key, "content": content}])

    noise = "test case succeeded\n" * 600
    trailer = "\n耗时：0.21s\n[输出已截断，显示 1～2000 / 5000 行；完整日志：build.log]"
    add("bash", {"command": "check"}, "工具执行失败：exit_code=7\n" + noise +
        "FAILED src/a.py:247: bad input\n" + noise + trailer)
    path = tmp_path / "a.py"
    path.write_text("version_one\n" + "print('sample')\n" * 300)
    manager = SummaryContext(CompactPolicy(100_000), None)
    previous = []
    for i in range(3):
        if i == 2:
            edit = await tools.get("edit").execute("a.py", "version_one", "version_two")
            assert edit.ok
            add("edit", {"path": "a.py", "old_string": "version_one", "new_string": "version_two"}, edit.content)
        result = await tools.get("read").execute("a.py")
        assert result.ok
        add("read", {"path": "a.py"}, result.content)
        original = deepcopy(msgs)
        view = await manager(msgs, [])
        assert msgs == original and view[:len(previous)] == previous
        group_messages(view)
        previous = view
        if i == 1:
            assert "见此前工具结果 call-3" in view[-1]["content"]
        else:
            assert view[-1]["content"] == result.content
    assert "version_two" in view[-1]["content"]
    log = view[2]["content"]
    assert log.startswith("工具执行失败：exit_code=7") and log.endswith(trailer)
    assert "call-1" in log and "FAILED src/a.py:247" in log

    def chars(items):
        return sum(len(m["content"]) for m in items if m["role"] == "tool")

    policy = CompactPolicy(model="DeepSeek-V4.1-Flash")
    try:
        from agent_ai.tokenization import FlashCounter
    except ModuleNotFoundError:
        counter = None
    else:
        counter = FlashCounter(Path("output/deepseek-v41-tokenizer-3bd368ab"), None)
    print("tool chars, estimated input, template input",
          [(chars(v), policy.estimate(v, []), counter.count(v, []) if counter else None) for v in (msgs, view)])
    assert chars(view) < chars(msgs) * .6 and policy.estimate(view, []) < policy.estimate(msgs, [])
    tight = SummaryContext(CompactPolicy(8500), None, enabled=False)
    clipped = await tight(msgs[:7], [])
    assert "见此前" not in clipped[-1]["content"] and "version_one" in clipped[-1]["content"]


@pytest.mark.parametrize("text", ["仅在项目内写入", "只能在当前工作区内创建文件", "只在此目录下修改文件",
                                  "写入范围：项目内", "Only write files inside the project."])
def test_explicit_scope(text):
    assert project_only([{"role": "user", "content": text}])
    assert not project_only([{"role": "tool", "content": text}, {"role": "user", "content": "查看目录"}])


async def test_project_write_boundary(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    outside = tmp_path / "existing"
    outside.write_text("unchanged")
    tools = build_default_registry(str(root))
    assert not (await tools.get("write").execute("../new", "bad")).ok
    assert not (await tools.get("edit").execute("linked/existing", "unchanged", "bad")).ok

    async def bash(command):
        return await execute(command, workspace_root=str(root), project_only=True)

    assert not (await bash("echo bad > ../new")).ok
    assert not (await bash("echo bad >> linked/existing")).ok
    assert not (await bash("printf x > ../temporary.sh")).ok
    assert (await bash("rm ../existing")).meta["requires_approval"]
    assert (await bash("rm -rf /")).meta["decision"] == "deny"
    if sys.platform == "darwin":
        assert (await bash("printf ok > local.sh")).ok
        assert (await bash('printf ok > "$TMPDIR/temp.txt"')).ok
        assert (root / "temp.txt").read_text() == "ok"
        assert not (await bash("bash -c 'echo bad > ../nested'")).ok
        assert not (await bash("printf 'echo bad > ../scripted' > local.sh && bash local.sh")).ok
        long = await bash("printf '%060000d' 0")
        assert long.ok and Path(long.meta["full_output_path"]).parent == root.resolve()
    assert {p.name for p in tmp_path.iterdir()} == {"project", "existing"}
    assert outside.read_text() == "unchanged"


@pytest.mark.skipif(sys.platform != "darwin" and not linux_backend(), reason="requires scoped Bash")
async def test_project_only_approval_stays_scoped(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "keep"
    outside.write_text("keep")
    store = SessionStore(tmp_path / "sessions")
    config = Config(api_key="offline", base_url="http://127.0.0.1:1", model="offline",
                    workspace=str(root), no_skills=True, max_steps=4)
    commands = iter(["echo bad > ../new", f"rm {shlex.quote(str(outside))}", "rm local"])
    (root / "local").touch()

    async def stream(messages, tools, **kwargs):
        command = next(commands, None)
        if command:
            yield StreamEvent("tool_call", tool_call_id=f"call-{len(messages)}", tool_name="bash",
                              tool_args_raw=json.dumps({"command": command}))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("仅在项目内写入。", config, store=store)
    for _ in range(2):
        assert state.stop_reason == "requires_approval"
        info = await app.approval_details(state.session_id, config, store=store)
        assert info["env_overrides"]["TMPDIR"] == ("/tmp" if sys.platform == "linux" else str(root.resolve()))
        state = await app.decide_approval(state.session_id, info["token"], "approve", config, store=store)
    assert state.stop_reason == "done" and not (root / "local").exists()
    assert outside.read_text() == "keep" and not (tmp_path / "new").exists()


@pytest.mark.parametrize("name", ["ls", "custom_list"])
async def test_scoped_registry_does_not_expose_extension(tmp_path, monkeypatch, name):
    from agent_core.tools import Tool
    from coding_agent.host.extensions import ExtensionRuntime

    extension = ExtensionRuntime(path=tmp_path / "plugin.py")
    extension.tools.register(Tool(name, "extension ls", {"type": "object"}))
    config = Config(api_key="offline", base_url="http://127.0.0.1:1", model="offline",
                    workspace=str(tmp_path), no_skills=True, discovery_tools=False)
    seen = []

    async def stream(messages, tools, **kwargs):
        seen.append({tool["function"]["name"] for tool in tools})
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    for task in ("查看文件", "仅在项目内写入"):
        await app.run_task(task, config, store=SessionStore(tmp_path / "sessions"), extension_runtime=extension)
    # Official names remain reserved even when the search plugin is disabled.
    assert (name in seen[0]) == (name == "custom_list")
    assert seen[1] == {"read", "edit", "write", "bash"}
