"""用固定的上游 unittest 检查工作区实现，不信任工作区内的测试副本。"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest


EVAL_ROOT = Path(__file__).resolve().parent
MANIFEST = EVAL_ROOT / "tasks/aider-python/manifest.json"


def main() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    tasks = {task["slug"]: task for task in manifest["tasks"]}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=tasks)
    args = parser.parse_args()
    task = tasks[args.task]
    original = EVAL_ROOT / "fixtures/aider-python" / args.task
    # Git 在 Windows 上可能转换换行；按上游 LF 字节计算哈希。
    for relative, expected in task["files"].items():
        content = (original / relative).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError(f"原始题目已改变：{args.task}/{relative}")

    # -I 排除隐式 cwd；只在检查原始测试前显式加入待测实现目录。
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path.cwd()))
    spec = importlib.util.spec_from_file_location("upstream_checks", original / task["test_file"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    if suite.countTestCases() != task["test_count"]:
        raise ValueError("原始测试收集数量与 manifest 不一致。")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if (
        result.wasSuccessful() and not result.skipped and result.testsRun == task["test_count"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
