"""公开子集的来源完整性、原始失败和独立验证，不请求模型。"""

import ast
import hashlib
import json
import shutil

from coding_agent.host.config import Config
from evals import runner


TASKS = runner.EVAL_ROOT / "tasks/aider-python"


def test_public_selection_is_fixed_complete_and_contains_no_example_solutions():
    manifest = json.loads((TASKS / "manifest.json").read_text(encoding="utf-8"))
    tasks = runner.load_tasks(TASKS)
    assert [task.id for task in tasks] == [task["id"] for task in manifest["tasks"]]
    assert len(tasks) == 5 and sum(task["test_count"] for task in manifest["tasks"]) == 87
    assert len(manifest["revision"]) == 40
    for task in manifest["tasks"]:
        fixture = runner.EVAL_ROOT / "fixtures/aider-python" / task["slug"]
        assert {path.relative_to(fixture).as_posix() for path in fixture.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts} == set(task["files"])
        for relative, expected in task["files"].items():
            data = (fixture / relative).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(data).hexdigest() == expected
        tree = ast.parse((fixture / task["test_file"]).read_text(encoding="utf-8"))
        assert sum(isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
                   for node in ast.walk(tree)) == task["test_count"]


async def test_original_public_stubs_fail_all_five_independent_checks(tmp_path):
    config = Config(model="test-model", api_key="unused", base_url="http://127.0.0.1:1", context_token_budget=8001)
    for task in runner.load_tasks(TASKS):
        result = await runner.run_task(task, config, output_dir=tmp_path)
        assert result.failure_kind == "context_overflow"
        verification = result.extra["verification"]
        assert verification["meta"]["exit_code"] == 1
        assert "Ran " in verification["meta"]["output"]
        assert "FAILED" in verification["meta"]["output"]


async def test_original_tests_are_used_even_if_workspace_tests_are_replaced(tmp_path):
    task = runner.load_tasks(TASKS)[0]
    shutil.copytree(runner.EVAL_ROOT / "fixtures" / task.fixture, tmp_path, dirs_exist_ok=True)
    (tmp_path / "transpose_test.py").write_text("raise AssertionError('changed copy')\n", encoding="utf-8")
    (tmp_path / "transpose.py").write_text(
        "def transpose(text):\n"
        "    lines = text.split('\\n')\n"
        "    result = []\n"
        "    for column in range(max(map(len, lines))):\n"
        "        last = max(i for i, row in enumerate(lines) if column < len(row))\n"
        "        result.append(''.join(row[column] if column < len(row) else ' '\n"
        "                              for row in lines[:last + 1]))\n"
        "    return '\\n'.join(result)\n",
        encoding="utf-8",
    )
    checked = await runner.execute_command(
        task.verify_command.replace("{eval_root}", str(runner.EVAL_ROOT)), workspace_root=str(tmp_path),
    )
    assert checked.ok, checked.content
    assert "Ran 12 tests" in checked.meta["output"]
