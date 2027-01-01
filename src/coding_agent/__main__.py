"""Shared console script and python -m coding_agent entry."""

# Reject mixed roots before importing even the framework's initializer.
import sys
from pathlib import Path

if set(map(Path, sys.modules["coding_agent"].__path__)) != {Path(__file__).resolve().parent}:
    raise ValueError("coding_agent 安装来源冲突，请在独立环境安装单一版本")

from .plugin_runtime.installation import verify_installation


def main():
    verify_installation()
    from coding_agent.host.main import main as run
    return run()


if __name__ == "__main__":
    main()
