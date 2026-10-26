"""评测 runner —— 必须自己写。

它决定这个项目能不能被量化，也决定简历上那几个数字可不可信。

指标口径（先在 README 里写死，再写代码，避免事后挑对自己有利的算法）：

    通过率     = 通过任务数 / 总任务数
    平均步数   = 所有任务的主循环轮数均值（含失败任务）
    平均 token = prompt + completion 的总量均值
    成本       = token 数 * 单价
    失败分类   = 工具误用 / 上下文丢失 / 循环 / 未定位到根因 / 超步数

判定一律用「可执行的检查」，不用模型自评：跑测试、比对退出码、比对文件内容。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Task:
    id: str
    fixture: str
    prompt: str
    verify_command: str
    max_steps: int = 20
    notes: str = ""


@dataclass
class Result:
    task_id: str
    passed: bool
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    failure_kind: str = ""
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def load_tasks(tasks_dir: str | Path = "evals/tasks") -> list[Task]:
    """读取 yaml 任务定义。"""
    import yaml

    tasks: list[Task] = []
    for path in sorted(Path(tasks_dir).glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        tasks.append(
            Task(
                id=str(data["id"]),
                fixture=str(data.get("fixture", "")),
                prompt=str(data.get("prompt", "")).strip(),
                verify_command=str(data.get("verify_command", "")),
                max_steps=int(data.get("max_steps", 20)),
                notes=str(data.get("notes", "")).strip(),
            )
        )
    return tasks


async def run_task(task: Task) -> Result:
    """跑一条任务：复制 fixture -> 起 agent -> 跑 verify -> 判定。"""
    raise NotImplementedError("核心：自己实现评测执行与判定")


def main() -> None:
    parser = argparse.ArgumentParser(description="评测 runner")
    parser.add_argument("--tasks", default="evals/tasks")
    parser.add_argument("--list", action="store_true", help="只列出任务")
    parser.add_argument("--only", default="", help="只跑指定 id")
    args = parser.parse_args()

    tasks = load_tasks(args.tasks)
    if args.list:
        for task in tasks:
            print(f"{task.id}\tfixture={task.fixture}\tmax_steps={task.max_steps}")
        return

    selected = [t for t in tasks if not args.only or t.id == args.only]
    print(f"共 {len(selected)} 条任务。执行逻辑待实现（见 run_task）。")


if __name__ == "__main__":
    main()
