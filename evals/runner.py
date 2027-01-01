"""串行执行可信的本地评测任务，保留每次运行的工作区与证据。"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from coding_agent.host.shell.execution import execute as execute_command


EVAL_ROOT = Path(__file__).resolve().parent


@dataclass
class Task:
    id: str
    fixture: str
    prompt: str
    verify_command: str
    max_steps: int = 20
    notes: str = ""
    timeout_sec: int = 300
    verify_timeout_sec: int = 30

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.id) is None:
            raise ValueError("任务 id 只能包含字母、数字、下划线和连字符，且以字母或数字开头。")
        for name in ("fixture", "prompt", "verify_command"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{name} 必须是非空文本，且不能包含空字节。")
        if not isinstance(self.notes, str):
            raise ValueError("notes 必须是文本。")
        for name in ("max_steps", "timeout_sec", "verify_timeout_sec"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} 必须是正整数。")


@dataclass
class Result:
    task_id: str
    passed: bool = False
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    failure_kind: str = ""
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def load_tasks(tasks_dir: str | Path = EVAL_ROOT / "tasks") -> list[Task]:
    import yaml

    paths = sorted(Path(tasks_dir).glob("*.yaml"))
    if not paths:
        raise ValueError("任务目录不存在或没有 YAML 任务。")
    tasks = []
    ids = set()
    for path in paths:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("任务必须是 YAML 对象。")
            task = Task(**data)
            if task.id in ids:
                raise ValueError(f"重复任务 id：{task.id}")
        except (TypeError, ValueError, yaml.YAMLError) as exc:
            raise ValueError(f"无效任务 {path.name}：{exc}") from exc
        ids.add(task.id)
        tasks.append(task)
    return tasks


def _fixture(task: Task, fixtures_dir: str | Path) -> Path:
    root = Path(fixtures_dir).resolve()
    source = (root / task.fixture).resolve()
    if source == root or not source.is_relative_to(root) or not source.is_dir():
        raise ValueError(f"fixture 必须是 fixtures 目录内存在的子目录：{task.fixture}")
    # copytree 默认跟随链接；拒绝链接，避免把外部文件带进副本。
    if any(p.is_symlink() or p.is_junction() for p in source.rglob("*")):
        raise ValueError("fixture 不能包含符号链接或 junction。")
    return source


def _write_json(path: Path, data: Any, api_key: str = "") -> None:
    def redact(value):
        if isinstance(value, str):
            if api_key:
                value = value.replace(api_key, "[REDACTED]")
            return re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", value)
        if isinstance(value, dict):
            return {redact(key): redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [redact(item) for item in value]
        return value

    path.write_text(json.dumps(redact(data), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def run_task(
    task: Task,
    config: Config,
    *,
    fixtures_dir: str | Path = EVAL_ROOT / "fixtures",
    output_dir: str | Path = EVAL_ROOT / "results",
) -> Result:
    """复制 fixture → 真实 Agent → 独立验证；每次保留独立目录。"""
    source = _fixture(task, fixtures_dir)
    output = Path(output_dir).resolve()
    if output.is_relative_to(source):
        raise ValueError("结果目录不能位于原 fixture 内。")
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"{task.id}-", dir=output))
    workspace = directory / "workspace"
    store = SessionStore(directory / "sessions")
    result = Result(task.id, extra={
        "directory": str(directory), "model": config.model,
        "task": asdict(task), "metrics_complete": True,
    })
    state = None
    phase = "setup"
    try:
        shutil.copytree(source, workspace, ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", ".pytest_cache",
        ))
        phase = "agent"
        try:
            async with asyncio.timeout(task.timeout_sec):
                state = await app.run_task(task.prompt, replace(
                    config, workspace=str(workspace), max_steps=task.max_steps,
                    session_dir=str(store.root),
                ), store=store)
        except TimeoutError:
            result.failure_kind = "agent_timeout"
            result.detail = f"Agent 超过 {task.timeout_sec} 秒。"
        except Exception as exc:
            result.failure_kind = "agent_error"
            # 不把可能包含请求信息/凭据的异常正文写入报告。
            result.detail = type(exc).__name__

        if state is None:
            result.extra["metrics_complete"] = False
            sessions = store.list_sessions()
            if sessions:
                try:
                    state = store.load(sessions[0], allow_pending=True)
                    pending = store.pending(sessions[0])
                    if pending:
                        state.step = pending["step"]
                        state.tokens_in = pending["tokens_in"]
                        state.tokens_out = pending["tokens_out"]
                except (OSError, ValueError) as exc:
                    result.extra["recovery_error"] = type(exc).__name__
        if state is not None:
            result.steps, result.tokens_in, result.tokens_out = state.step, state.tokens_in, state.tokens_out
            result.extra.update(session_id=state.session_id, stop_reason=state.stop_reason)
            if state.stop_reason.startswith("model_error:") or state.stop_reason == "invalid_response":
                result.extra["metrics_complete"] = False
            if not result.failure_kind and state.stop_reason != "done":
                result.failure_kind = state.stop_reason
                result.detail = f"Agent 停止：{state.stop_reason}"

        # 即使 Agent 提前停止，也保留独立验证的结果；不能靠最终正文判通过。
        phase = "verify"
        command = task.verify_command.replace("{eval_root}", str(EVAL_ROOT))
        verification = await execute_command(
            command, task.verify_timeout_sec, workspace_root=str(workspace),
        )
        result.extra["verification"] = asdict(verification)
        if not result.failure_kind and not verification.ok:
            result.failure_kind = "verify_timeout" if verification.meta.get("timed_out") else "verify_failed"
            result.detail = verification.content
        result.passed = not result.failure_kind and verification.ok
    except asyncio.CancelledError:
        result.failure_kind = "cancelled"
        result.extra["metrics_complete"] = False
        raise
    except Exception as exc:
        result.failure_kind = result.failure_kind or f"{phase}_error"
        result.detail = f"{phase}: {type(exc).__name__}"
    finally:
        _write_json(directory / "result.json", asdict(result), config.api_key)
    return result


def summarize(results: list[Result]) -> dict[str, Any]:
    if not results:
        raise ValueError("不能汇总空任务集。")
    count = len(results)
    passed = sum(r.passed for r in results)
    return {
        "total": count, "passed": passed, "pass_rate": passed / count,
        "mean_steps": sum(r.steps for r in results) / count,
        "mean_tokens_in": sum(r.tokens_in for r in results) / count,
        "mean_tokens_out": sum(r.tokens_out for r in results) / count,
        "mean_tokens": sum(r.tokens_in + r.tokens_out for r in results) / count,
        "metrics_complete": all(r.extra.get("metrics_complete", True) for r in results),
        "failures": dict(Counter(r.failure_kind for r in results if not r.passed)),
    }


async def run_suite(
    tasks: list[Task], config: Config, *,
    fixtures_dir: str | Path = EVAL_ROOT / "fixtures",
    output_dir: str | Path = EVAL_ROOT / "results",
) -> dict[str, Any]:
    if not tasks:
        raise ValueError("没有选中的任务。")
    # 配置错误在任何 API 请求前暴露，不把无效任务静默剔除。
    sources = [_fixture(task, fixtures_dir) for task in tasks]
    output = Path(output_dir).resolve()
    if any(output.is_relative_to(source) for source in sources):
        raise ValueError("结果目录不能位于原 fixture 内。")
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="run-", dir=output))
    results = []
    for task in tasks:
        results.append(await run_task(task, config, fixtures_dir=fixtures_dir, output_dir=directory))
        # 每条结束都更新，后续任务中断时已完成结果仍在。
        report = {
            "directory": str(directory), "summary": summarize(results),
            "results": [asdict(result) for result in results],
            "selected_tasks": [task.id for task in tasks],
            "completed": len(results) == len(tasks),
        }
        _write_json(directory / "summary.json", report, config.api_key)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="评测 runner（运行仓库内可信任务）")
    parser.add_argument("--tasks", default=str(EVAL_ROOT / "tasks"))
    parser.add_argument("--fixtures", default=str(EVAL_ROOT / "fixtures"))
    parser.add_argument("--output", default=str(EVAL_ROOT / "results"))
    parser.add_argument("--list", action="store_true", help="离线列出任务")
    parser.add_argument("--only", default="", help="只跑指定 id")
    args = parser.parse_args()

    try:
        tasks = load_tasks(args.tasks)
        selected = [task for task in tasks if not args.only or task.id == args.only]
        if not selected:
            raise ValueError("没有选中的任务，请检查 --only。")
        if args.list:
            for task in selected:
                print(f"{task.id}\tfixture={task.fixture}\tmax_steps={task.max_steps}")
            return 0
        report = asyncio.run(run_suite(
            selected, Config.from_env(), fixtures_dir=args.fixtures, output_dir=args.output,
        ))
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"评测未启动或报告保存失败：{type(exc).__name__}。请检查任务、路径与环境配置。")
        return 2
    summary = report["summary"]
    print(f"通过 {summary['passed']}/{summary['total']} ({summary['pass_rate']:.1%})，"
          f"平均步数 {summary['mean_steps']:.2f}，平均 token {summary['mean_tokens']:.2f}")
    if not summary["metrics_complete"]:
        print("部分运行的用量不完整；均值仅包含已报告/已保存的计数。")
    print(f"报告：{Path(report['directory']) / 'summary.json'}")
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
