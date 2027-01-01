"""真实 API 两轮修改与保存；测试判定独立于模型自述。"""

import asyncio
from dataclasses import replace
import subprocess
import sys
from uuid import uuid4

from coding_agent.host.runtime import run_task, submit_turn
from coding_agent.core.context import group_messages
from coding_agent.host.session.store import SessionStore


async def test_live_two_turns_edit_then_add_tests(api_config, tmp_path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (workspace / "test_calc.py").write_text("# Add unittest tests here.\n", encoding="utf-8")
    marker = uuid4().hex
    store = SessionStore(tmp_path / "sessions")
    config = replace(api_config, workspace=str(workspace), max_steps=8, use_summary=False)
    async with asyncio.timeout(240):
        first = await run_task(
            f"Remember the conversation label {marker}. Fix add in calc.py to add two numbers. "
            "Use read/edit only. Leave test_calc.py unchanged. Finish after the edit succeeds.",
            config, store=store,
        )
        assert first.finished, first.stop_reason
        checked = subprocess.run([sys.executable, "-c", "from calc import add; assert add(2, 3) == 5"],
                                 cwd=workspace, capture_output=True, timeout=10)
        assert checked.returncode == 0
        assert (workspace / "test_calc.py").read_text(encoding="utf-8") == "# Add unittest tests here.\n"
        assert store.load(first.session_id) == first
        # 使用新的存储对象重新打开，并故意传入无效工作区，必须使用保存的绑定。
        reopened = SessionStore(store.root)
        second = await submit_turn(
            first.session_id,
            "Now add runnable unittest tests for positive and negative inputs to test_calc.py. "
            "Use read/edit only, do not modify calc.py. Include the conversation label from my "
            "previous request verbatim in your final response.",
            replace(config, workspace=str(tmp_path / "missing")), store=reopened,
        )
    assert second.finished, second.stop_reason
    assert second.session_id == first.session_id
    assert second.turn_start_step == first.step < second.step <= first.step + config.max_steps
    assert second.tokens_in > first.tokens_in and second.tokens_out > first.tokens_out
    assert second.messages[:len(first.messages)] == first.messages
    assert marker in second.messages[-1]["content"]
    assert sum(m["role"] == "user" for m in second.messages) == 2
    group_messages(second.messages)
    assert reopened.pending(first.session_id) is None
    assert reopened.load(first.session_id) == second
    checked = subprocess.run([sys.executable, "-m", "unittest", "-v", "test_calc"],
                             cwd=workspace, capture_output=True, timeout=10)
    assert checked.returncode == 0 and b"Ran 0 tests" not in checked.stderr
