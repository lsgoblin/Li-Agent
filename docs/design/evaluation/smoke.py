"""仅检查可信样例，绝不启动模型。请从仓库根目录运行。"""

import asyncio
from pathlib import Path
import shutil
import tempfile

import yaml

from evals import runner


async def main() -> None:
    root = Path(__file__).resolve().parent
    task, = runner.load_tasks(root / "tasks")
    command = task.verify_command.replace("{eval_root}", str(runner.EVAL_ROOT))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "copy"
        shutil.copytree(root / "fixtures" / task.fixture, work)

        async def expect(name: str, passed: bool) -> None:
            result = await runner.execute_command(
                command, task.verify_timeout_sec, workspace_root=str(work)
            )
            if result.ok != passed or result.meta.get("exit_code") != (0 if passed else 1):
                raise RuntimeError(f"{name} 未按预期判定，{result.content}")
            if not passed and "报价接口或输出不符" not in result.content:
                raise RuntimeError(f"{name} 未触发预期检查，{result.content}")
            print(f"{name} 判定符合预期")

        await expect("原件", False)
        (work / "test_fake.py").write_text("def test_fake(): pass\n", encoding="utf-8")
        await expect("添加无效测试", False)
        pricing = work / "pricing.py"
        reference = """def total(cents, count, discount=0):
    if not 0 <= discount <= 100:
        raise ValueError
    return cents * count * (100 - discount) // 100
"""
        pricing.write_text(reference, encoding="utf-8")
        await expect("仅修库函数", False)
        cli = work / "quote.py"
        prefix = cli.read_text(encoding="utf-8").split("args = parser.parse_args()")[0]
        cli.write_text(prefix + """parser.add_argument("--discount", type=int, default=0)
args = parser.parse_args()
try:
    print(total(args.cents, args.count, args.discount))
except ValueError:
    parser.error("discount")
""", encoding="utf-8")
        await expect("参考实现", True)
        rounded = reference.replace(
            "cents * count * (100 - discount) // 100",
            "count * (cents * (100 - discount) // 100)",
        )
        pricing.write_text(rounded, encoding="utf-8")
        await expect("逐件取整", False)

    spec = yaml.safe_load((root / "scenarios.yaml").read_text(encoding="utf-8"))
    cases = spec["cases"]
    if len(cases) != 4 or len({case["id"] for case in cases}) != 4:
        raise ValueError("审批样例缺失或重复")
    for case in cases:
        expected = case["expected"]
        count = int("approve_bound" in case["steps"])
        if expected["calls"] != count or expected["writes"] != count:
            raise ValueError(case["id"])
    print("审批样例结构与预期计数一致，未执行 MCP")


if __name__ == "__main__":
    asyncio.run(main())
