"""离线验证 runner 的判定与落盘；模型闭环仅使用真实 API。"""

from dataclasses import asdict, replace
import json
from pathlib import Path
import shutil

import pytest
import yaml

from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from evals import runner


def offline_config():
    # 保护内容超预算，真实应用在发请求前返回 context_overflow。
    return Config(model="test-model", api_key="unused", base_url="http://127.0.0.1:1", context_token_budget=8001)


def test_load_tasks_and_reject_invalid_definitions(tmp_path):
    task = runner.load_tasks()[0]
    assert task.id == "001-sum-off-by-one"
    with pytest.raises(ValueError, match="没有 YAML"):
        runner.load_tasks(tmp_path)
    data = asdict(task)
    for updates in ({"max_steps": True}, {"verify_timeout_sec": 0}, {"prompt": ""},
                    {"id": "../escape"}, {"fixture": None}, {"typo": 1}):
        (tmp_path / "task.yaml").write_text(yaml.safe_dump(data | updates), encoding="utf-8")
        with pytest.raises(ValueError, match="无效任务"):
            runner.load_tasks(tmp_path)
    (tmp_path / "task.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    (tmp_path / "duplicate.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="重复任务"):
        runner.load_tasks(tmp_path)


async def test_verifier_rejects_original_and_changed_tests_but_accepts_fix(tmp_path):
    task = runner.load_tasks()[0]
    workspace = tmp_path / "calc"
    shutil.copytree(runner.EVAL_ROOT / "fixtures/calc", workspace)
    original = await runner.execute_command(task.verify_command, workspace_root=str(workspace))
    assert not original.ok and original.meta["exit_code"] != 0
    (workspace / "tests/test_calc.py").write_text("def test_fake(): pass\n", encoding="utf-8")
    cheated = await runner.execute_command(task.verify_command, workspace_root=str(workspace))
    assert not cheated.ok
    (workspace / "calc.py").write_text("def sum_to(n): return sum(range(n + 1))\n", encoding="utf-8")
    fixed = await runner.execute_command(task.verify_command, workspace_root=str(workspace))
    assert fixed.ok, fixed.content


async def test_offline_suite_counts_failures_and_keeps_independent_evidence(tmp_path):
    task = runner.load_tasks()[0]
    # verification 即使成功，Agent 提前停止也不能判通过。
    success = replace(task, id="verify-success", verify_command='python -c "print(123)"')
    report = await runner.run_suite([task, success], offline_config(), output_dir=tmp_path)
    summary = report["summary"]
    assert summary["total"] == 2 and summary["passed"] == 0
    assert summary["failures"] == {"context_overflow": 2}
    assert summary["mean_steps"] == summary["mean_tokens"] == 0
    assert report["completed"]
    saved = json.loads((Path(report["directory"]) / "summary.json").read_text(encoding="utf-8"))
    assert saved == report
    for index, result in enumerate(report["results"]):
        assert result["extra"]["verification"]["ok"] is bool(index)
        directory = Path(result["extra"]["directory"])
        assert json.loads((directory / "result.json").read_text(encoding="utf-8")) == result
        assert (directory / "workspace/calc.py").read_bytes() == (runner.EVAL_ROOT / "fixtures/calc/calc.py").read_bytes()
        state = SessionStore(directory / "sessions").load(result["extra"]["session_id"])
        assert state.stop_reason == "context_overflow"


async def test_verification_timeout_is_retained(tmp_path):
    task = replace(runner.load_tasks()[0], verify_command='python -c "import time; time.sleep(30)"',
                   verify_timeout_sec=1)
    result = await runner.run_task(task, offline_config(), output_dir=tmp_path)
    assert not result.passed
    assert result.extra["verification"]["meta"]["timed_out"]
    assert result.failure_kind == "context_overflow"


async def test_unreachable_model_is_counted_without_exposing_key(tmp_path):
    config = Config(model="test-model", api_key="sk-eval-secret", base_url="http://127.0.0.1:1")
    result = await runner.run_task(runner.load_tasks()[0], config, output_dir=tmp_path)
    assert not result.passed and result.steps == 1
    assert result.failure_kind.startswith("model_error:")
    assert not result.extra["metrics_complete"]
    saved = (Path(result.extra["directory"]) / "result.json").read_text(encoding="utf-8")
    assert config.api_key not in saved


async def test_bad_fixture_and_recursive_output_are_rejected_before_run(tmp_path):
    task = runner.load_tasks()[0]
    for fixture in ("../tasks", ".", "missing"):
        with pytest.raises(ValueError, match="fixture"):
            await runner.run_suite([replace(task, fixture=fixture)], offline_config(), output_dir=tmp_path)
    with pytest.raises(ValueError, match="原 fixture"):
        await runner.run_suite([task], offline_config(), output_dir=runner.EVAL_ROOT / "fixtures/calc/output")
    assert not list(tmp_path.iterdir())


def test_summary_includes_failed_task_usage_and_reports_incomplete_metrics():
    summary = runner.summarize([
        runner.Result("passed", True, steps=2, tokens_in=100, tokens_out=20),
        runner.Result("failed", steps=4, tokens_in=300, tokens_out=40,
                      failure_kind="max_steps", extra={"metrics_complete": False}),
    ])
    assert summary == {
        "total": 2, "passed": 1, "pass_rate": 0.5, "mean_steps": 3,
        "mean_tokens_in": 200, "mean_tokens_out": 30, "mean_tokens": 230,
        "metrics_complete": False, "failures": {"max_steps": 1},
    }


def test_cli_list_is_offline_and_unknown_id_fails(monkeypatch, capsys):
    monkeypatch.setattr(runner.Config, "from_env", lambda: pytest.fail("不应读取密钥或请求 API"))
    monkeypatch.setattr("sys.argv", ["evals.runner", "--list"])
    assert runner.main() == 0
    assert "001-sum-off-by-one" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["evals.runner", "--only", "typo"])
    assert runner.main() == 2


def test_cli_returns_one_and_saves_report_for_failed_eval(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(runner.Config, "from_env", offline_config)
    monkeypatch.setattr("sys.argv", ["evals.runner", "--output", str(tmp_path)])
    assert runner.main() == 1
    assert "通过 0/1" in capsys.readouterr().out
    assert len(list(tmp_path.glob("run-*/summary.json"))) == 1


async def test_storage_error_keeps_evidence_and_still_verifies(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        raise OSError("sensitive error body")

    monkeypatch.setattr(SessionStore, "new_session", fail)
    result = await runner.run_task(runner.load_tasks()[0], offline_config(), output_dir=tmp_path)
    assert result.failure_kind == "agent_error" and result.detail == "OSError"
    assert not result.extra["metrics_complete"]
    assert result.extra["verification"]["meta"]["exit_code"] != 0
    assert (Path(result.extra["directory"]) / "result.json").is_file()


def test_json_redacts_credentials_and_preserves_valid_json(tmp_path):
    key = 'secret"with-quote'
    target = tmp_path / "result.json"
    runner._write_json(target, {"detail": f"{key} sk-other-secret", "task": "task-1"}, key)
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "detail": "[REDACTED] [REDACTED]", "task": "task-1",
    }
    runner._write_json(target, {"detail": "1", "steps": 1, "passed": True}, "1")
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "detail": "[REDACTED]", "steps": 1, "passed": True,
    }


async def test_live_eval_can_be_repeated_from_untouched_fixture(api_config, tmp_path):
    task = runner.load_tasks()[0]
    source = runner.EVAL_ROOT / "fixtures/calc/calc.py"
    original = source.read_bytes()
    directories = []
    for _ in range(2):
        report = await runner.run_suite([task], api_config, output_dir=tmp_path)
        result = report["results"][0]
        assert result["passed"], result
        assert result["extra"]["stop_reason"] == "done"
        assert result["steps"] > 0 and result["tokens_in"] > 0 and result["tokens_out"] > 0
        assert result["extra"]["verification"]["meta"]["exit_code"] == 0
        assert source.read_bytes() == original
        directories.append(result["extra"]["directory"])
    assert len(set(directories)) == 2


async def test_live_eval_failure_classification_and_agent_timeout(api_config, tmp_path):
    task = replace(runner.load_tasks()[0], prompt="不要调用任何工具，直接回复 OK。")
    failed = await runner.run_task(task, api_config, output_dir=tmp_path)
    assert failed.extra["stop_reason"] == "done"
    assert failed.failure_kind == "verify_failed" and not failed.passed
    timeout = await runner.run_task(replace(
        task, verify_command='python -c "import time; time.sleep(30)"', verify_timeout_sec=1,
    ), api_config, output_dir=tmp_path)
    assert timeout.failure_kind == "verify_timeout" and not timeout.passed
    interrupted = await runner.run_task(replace(
        task, prompt='先用 bash 执行 python -c "import time; time.sleep(30)"，等待结果再完成。',
        timeout_sec=1,
    ), api_config, output_dir=tmp_path)
    assert interrupted.failure_kind == "agent_timeout" and not interrupted.passed
    assert not interrupted.extra["metrics_complete"]
    assert interrupted.extra["verification"]["meta"]["exit_code"] != 0
