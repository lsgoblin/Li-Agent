"""Frontend removal, selection, and transport boundaries in fresh processes."""

from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

import coding_agent
from coding_agent.cli.entry import invocation, rpc_entry, terminal_entry
from coding_agent.plugin_runtime.official import Installed
from coding_agent.plugin_runtime.profile import HarnessProfile, Service


def test_nested_command_reuses_its_own_frontend_and_restores_outer_context(monkeypatch):
    loaded = []
    load = Installed.load

    def track(self):
        loaded.append(self.descriptor.id)
        return load(self)

    monkeypatch.setattr(Installed, "load", track)
    worker = HarnessProfile(bindings=(("entry", "builtin.entry.rpc"),))
    with invocation(worker) as route:
        assert route == ("rpc", ())
        outer = rpc_entry(worker)
        with invocation(HarnessProfile()) as nested:
            assert nested == ("chat", ())
            assert terminal_entry(False).route == nested
        assert rpc_entry(worker) is outer
    assert rpc_entry(worker) is not outer
    assert loaded == ["builtin.entry.rpc", "builtin.entry.chat", "builtin.entry.rpc"]


@pytest.mark.parametrize("route", [("rpc", ("--listen", "0")), ("run", ("test",)), None])
def test_frontend_cannot_inject_command_or_listener(route):
    custom = Service("local.entry", "entry", lambda _: SimpleNamespace(route=route))
    profile = HarnessProfile(bindings=(("entry", custom.plugin_id),), providers=(custom,))
    with pytest.raises(ValueError, match="监听"):
        with invocation(profile):
            pytest.fail("invalid entry dispatched")


@pytest.mark.parametrize("missing", ["chat", "fullscreen", "rpc"])
def test_optional_frontend_removed(tmp_path, missing):
    source = Path(coding_agent.__file__).resolve().parent.parent
    for package in ("coding_agent", "agent_core", "agent_ai"):
        shutil.copytree(source / package, tmp_path / package, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(tmp_path / "coding_agent/plugins/entry" / missing)
    subprocess.run([sys.executable, "-I", "-c", _PROBE, str(tmp_path), missing],
                   cwd=tmp_path, check=True, timeout=30)


_PROBE = r"""
import json
import os
from pathlib import Path
import sys

source, missing = sys.argv[1:]
if source:
    sys.path.insert(0, source)
for key in tuple(os.environ):
    if key.startswith("AGENT_"):
        del os.environ[key]
home = Path.cwd() / "home"
user = home / ".coding-agent"
user.mkdir(parents=True)
os.environ.update(HOME=str(home), USERPROFILE=str(home), TERM="xterm-256color")
(user / "profiles.toml").write_text(
    '[profile.unavailable]\nentry="builtin.entry.' + missing + '"\n'
    '[profile.worker]\nentry="builtin.entry.rpc"\n')
(user / "settings.json").write_text('{"harnessProfile":"worker"}')
from typer.testing import CliRunner
import coding_agent
from coding_agent.cli import main
from coding_agent.host.session.store import SessionStore
from coding_agent.sdk import AgentSession

if source:
    assert Path(coding_agent.__file__).parent.parent == Path(source)
prefix = "coding_agent.plugins.entry."
runner = CliRunner()
sid = SessionStore("sessions").new_session("history", workspace=str(Path.cwd()))
for command in (["--help"], ["run", "--help"], ["--profile", "unavailable", "history", sid,
                 "--sessions-dir", "sessions"], ["--profile", "unavailable", "sessions",
                 "--sessions-dir", "sessions"]):
    result = runner.invoke(main.app, command)
    assert result.exit_code == 0, (command, result.output, result.exception)
for command in (["--profile", "unavailable"], ["--profile", "unavailable", "services"]):
    result = runner.invoke(main.app, command)
    assert result.exit_code == 2 and "builtin.entry." + missing in result.output, result.output
assert not any(key.startswith(prefix) for key in sys.modules)
assert not {"coding_agent.cli.chat", "coding_agent.cli.rpc", "coding_agent.cli.rpc_tcp"} & sys.modules.keys()

# Only an explicit profile or subcommand can select RPC. A settings default never opens it.
assert runner.invoke(main.app, []).exit_code == 2
assert not any(key.startswith(prefix + "rpc") for key in sys.modules)
os.environ.update(AGENT_API_KEY="test-only", AGENT_MODEL="test", AGENT_BASE_URL="http://127.0.0.1:1")
result = runner.invoke(main.app, ["--profile", "unavailable", "rpc"],
                       input='{"id":1,"type":"status"}\n')
if missing == "rpc":
    assert result.exit_code == 2 and "builtin.entry.rpc" in result.output, result.output
else:
    assert result.exit_code == 0 and json.loads(result.stdout)["success"], result.output
    from coding_agent.cli.rpc import RpcServer
    assert RpcServer.__module__ == prefix + "rpc.rpc"
assert prefix + "rpc.rpc_tcp" not in sys.modules

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from coding_agent.cli.chat import new_prompt

for full_screen, key in ((False, "chat"), (True, "fullscreen")):
    if key == missing:
        continue
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt(full_screen=full_screen)
        assert hasattr(prompt, "_sidebar") is full_screen
assert {name for name in sys.modules if name.startswith(prefix) and name.endswith(".plugin")} == {
    prefix + key + ".plugin" for key in {"chat", "fullscreen", "rpc"} - {missing}
}
"""


def test_disabled_entry_rejected_even_inside_an_active_invocation():
    with invocation(HarnessProfile()):
        with pytest.raises(ValueError, match="服务不可用"):
            terminal_entry(False, disabled=("builtin.entry.chat",))
        with pytest.raises(ValueError, match="服务不可用"):
            rpc_entry(disabled=("builtin.entry.rpc",))


@pytest.mark.parametrize("transport", ["stdio", "tcp"])
def test_cached_entry_and_borrowed_rpc_recheck_installation(tmp_path, transport):
    source = Path(coding_agent.__file__).resolve().parent
    copy = tmp_path / "coding_agent"
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns("__pycache__"))
    code = """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from coding_agent.cli.entry import invocation, rpc_entry
from coding_agent.plugin_runtime.profile import HarnessProfile

profile = HarnessProfile(bindings=(("entry", "builtin.entry.rpc"),))
with invocation(profile):
    borrowed = rpc_entry(profile)
    target = "rpc.py" if sys.argv[2] == "stdio" else "rpc_tcp.py"
    path = Path(sys.argv[1]) / "coding_agent/plugins/entry/rpc" / target
    with path.open("ab") as stream:
        stream.write(b"# changed")
    for operation in (lambda: rpc_entry(profile), lambda: getattr(borrowed, sys.argv[2])):
        try:
            operation()
        except ValueError as exc:
            assert "安装来源已变化" in str(exc)
        else:
            raise AssertionError("stale frontend")
    assert "coding_agent.plugins.entry.rpc." + path.stem not in sys.modules
"""
    subprocess.run([sys.executable, "-I", "-c", code, str(tmp_path), transport], check=True, timeout=30)
