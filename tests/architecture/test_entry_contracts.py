"""Exercise public boundaries in a new interpreter before and after layout changes."""

from importlib.metadata import version
from pathlib import Path
import subprocess
import sys
import tomllib


def test_script_and_module_agree(tmp_path):
    for cmd in ([sys.executable, "-m", "coding_agent"], [str(Path(sys.executable).with_name("li-agent.exe" if sys.platform == "win32" else "li-agent"))]):
        proc = subprocess.run([*cmd, "--version"], cwd=tmp_path, check=True, capture_output=True, text=True)
        assert proc.stdout.strip() == "li-agent " + version("Li-Agent")


def test_tools_and_rpc_are_lazy():
    subprocess.run([sys.executable, "-c", """
import sys
from coding_agent.core import tools as previous
from coding_agent.host import tools
from coding_agent.host.entry import rpc_entry

assert "coding_agent.plugins.shell.plugin" not in sys.modules
assert callable(tools.BashOptions) and callable(tools.create_local_bash_operations)
assert callable(tools.build_default_registry)
assert "coding_agent.plugins.shell.plugin" not in sys.modules
assert callable(tools.create_bash_tool)
for name in ("BashOptions","create_local_bash_operations","build_default_registry","create_bash_tool"):
    assert getattr(tools, name) is getattr(previous, name)
from coding_agent.cli.rpc import RpcServer
assert RpcServer is rpc_entry().stdio.RpcServer
assert "coding_agent.plugins.entry.rpc.rpc_tcp" not in sys.modules
from coding_agent.cli import rpc_tcp
assert rpc_tcp.listen_rpc is rpc_entry().tcp.listen_rpc
"""], check=True)


def test_runtime_entry_files_are_present():
    root = Path(__file__).resolve().parents[2] / "src/coding_agent"
    catalog = tomllib.loads((root / "plugins/catalog.toml").read_text(encoding="utf-8"))
    ids = catalog["plugins"] + catalog["services"]
    assert len(set(ids)) == len(ids) == 33
    for key in ids:
        package = root.joinpath(*key.replace("builtin.", "plugins.", 1).split("."))
        assert (package / "plugin.toml").is_file() and (package / "plugin.py").is_file()
    for script in ("host/isolated_worker.py", "plugins/web_fetch/pdf_worker.py",
                   "host/shell/wsl_supervisor.py"):
        assert (root / script).is_file()


def test_supervisor_with_an_isolated_python(tmp_path):
    import base64
    import shutil
    import pytest
    from coding_agent.host.shell import wsl_supervisor

    if sys.platform == "win32" or not shutil.which("bash"):
        pytest.skip("needs a POSIX Python and Bash")
    command = base64.b64encode(b"printf isolated-output; exit 7").decode("ascii")
    result = subprocess.run([sys.executable, "-I", "-S", "-B", wsl_supervisor.__file__, command],
                            cwd=tmp_path, capture_output=True, timeout=15)
    assert result.returncode == 7 and result.stdout == b"isolated-output", result.stderr
