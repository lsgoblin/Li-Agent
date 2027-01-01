"""在空仓库中用 Git 验证本地文件与可发布资产的边界。"""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("git") is None, reason="需要 Git")
def test_repository_gitignore(tmp_path):
    local = {
        ".env", ".env.local", ".env.production", ".env.bak", ".envrc", "demo/.env.test",
        ".secrets/key", "private.key", ".venv/bin/python", "build/pkg.py",
        "dist/package.whl", "src/module/__pycache__/main.pyc", ".coverage.worker",
        ".pytest_cache/v/cache/nodeids", ".ruff_cache/check", ".mypy_cache/check",
        ".idea/workspace.xml", ".vscode/settings.json", ".vscode/launch.json", "Thumbs.db", ".DS_Store",
        ".agent-sessions/session.jsonl", ".coding-agent/packages/index.json",
        ".coding-agent/storage/plugin/state.json", "output/export.html",
        "evals/results/run-1/summary.json", "evals/fixtures/calc/.git",
        "docs/design/archive/previous.md", "docs/tasks/20990101-tasks.md", "docs/history/handoff-20990101-demo.md",
        "docs/history/day01-handoff.md", "docs/Notes/example.md",
        "docs/reports/local/experiment/README.md", "docs/reports/demo/raw/events.jsonl",
    }
    shared = {
        ".env.example", ".env.dev.example", "uv.lock", "pyproject.toml", ".AGENTS.md",
        ".coding-agent/settings.json", ".coding-agent/skills/example/SKILL.md",
        ".coding-agent/prompts/review.md", ".coding-agent/extensions/extension.py",
        ".vscode/extensions.json", "docs/tasks/README.md", "docs/history/log-example.md",
        "docs/assets/li-agent-welcome.png", "docs/reports/demo/README.md",
        "docs/reports/demo/results.json", "docs/reports/demo/samples.csv",
        "docs/reports/20261221-vision/actual.png", "evals/fixtures/calc/calc.py",
        "evals/tasks/demo.yaml", "tests/fixtures/events.jsonl", "tests/fixtures/output/example.txt",
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", "--template="], cwd=tmp_path, env=env, check=True)
    shutil.copyfile(Path(__file__).resolve().parents[1] / ".gitignore", tmp_path / ".gitignore")
    result = subprocess.run(
        ["git", "-c", f"core.excludesFile={os.devnull}", "check-ignore", "--no-index", "--stdin"],
        cwd=tmp_path, env=env, check=True, text=True, capture_output=True,
        input="\n".join(sorted(local | shared)) + "\n",
    )
    assert set(result.stdout.splitlines()) == local
