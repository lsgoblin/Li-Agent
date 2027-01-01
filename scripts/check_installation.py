"""Run with the target Python before startup, especially after replacing a regular package."""

from importlib.machinery import PathFinder
from pathlib import Path
import sys


def check():
    # Running a file puts scripts/ first. Model python -m from the current directory.
    search = sys.path if sys.flags.safe_path else [str(Path.cwd()), *sys.path[1:]]
    spec = PathFinder.find_spec("coding_agent", search)
    if spec is None or spec.origin is not None:
        raise SystemExit("未找到命名空间包或有旧版普通包优先，请清理安装环境")
    roots = {Path(path).resolve() for path in spec.submodule_search_locations}
    if len(roots) != 1:
        raise SystemExit("coding_agent 安装来源冲突")
    root, = roots
    for file in ("__main__.py", "sdk.py", "host/version.py", "plugin_runtime/installation.py",
                 "plugins/catalog.toml", "bundles/base.toml", "profiles/reader.toml"):
        path = root / file
        if not path.is_file() or path.resolve() != path:
            raise SystemExit(f"安装不完整或存在重定向：{file}")
    return root


if __name__ == "__main__":
    print(check())
