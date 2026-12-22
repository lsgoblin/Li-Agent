"""Run the offline security suite in a clean source copy on each target OS."""

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SUITES = (
    "release_boundaries", "security_boundaries", "security_continuation", "tool_environment",
    "output_guards", "session_export", "session_retention", "permission_modes", "discovery",
    "bash", "bash_alignment", "bash_remaining", "skill_links", "skill_read", "sandbox_limits",
    "approval", "mcp", "p1_tools", "activity_limits", "child_limits",
)


def main():
    if (ROOT / ".env").exists():
        raise SystemExit("请在不含 .env 的独立源码副本中运行。")
    if not shutil.which("rg"):
        raise SystemExit("请先安装 ripgrep 并将 rg 加入 PATH。")
    if sys.platform == "win32" and not Path("C:/Windows/System32/bash.exe").is_file():
        print("未检测到旧版 WSL 启动器，对应测试会跳过。", flush=True)
    print(platform.system(), platform.release(), platform.machine(), platform.python_version(), flush=True)
    with tempfile.TemporaryDirectory(prefix="li-platform-") as directory:
        home = Path(directory)
        env = {name: os.environ[name] for name in (
            "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMW6432", "SYSTEMDRIVE", "LANG", "LC_ALL",
        ) if name in os.environ}
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), *os.get_exec_path()])
        env.update(HOME=directory, USERPROFILE=directory, PYTHONPATH=str(ROOT / "src"),
                   PYTHONUTF8="1", TERM="xterm-256color", COLUMNS="180",
                   TMPDIR=directory, TEMP=directory, TMP=directory)
        for key in ("APPDATA", "LOCALAPPDATA"):
            (home / key).mkdir()
            env[key] = str(home / key)
        if sys.platform == "linux":
            backend = Path.home() / ".local/bin/bwrap"
            if backend.is_file() and not Path("/usr/bin/bwrap").exists():
                target = home / ".local/bin/bwrap"
                target.parent.mkdir(parents=True)
                target.symlink_to(backend.resolve())
        paths = [f"tests/coding_agent/test_{name}.py" for name in SUITES]
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "--tb=short",
                               "--basetemp", str(home / "cases"), *paths],
                              cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
