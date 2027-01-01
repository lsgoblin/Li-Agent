"""Fresh interpreter checks for removing and adding an installed business package."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tests.coding_agent.harness.copy_install import copy_installation


@pytest.fixture
def installation(tmp_path, monkeypatch):
    package = copy_installation(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "work").mkdir()
    return package


def invoke(package, code):
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", _SETUP + code, str(package.parent)],
                   cwd=package.parent / "work", check=True, timeout=30)


_SETUP = """
import asyncio
from dataclasses import replace
from pathlib import Path
import sys

sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "dependencies")]
from coding_agent.plugin_runtime.inventory import PACKAGES
from coding_agent.host.config import Config
from coding_agent.host.command_index import visible_commands, COMMAND_NAMES
from coding_agent.host.builder import AgentBuilder
from coding_agent.plugin_runtime.profile import HarnessProfile
from coding_agent.plugin_runtime.installation import INSTALL

assert INSTALL.parent == Path(sys.argv[1]).resolve()
config = Config("unused", "unused", "unused", workspace=str(Path.cwd()))
"""


@pytest.mark.parametrize("drop_reference", [False, True])
def test_todo_physically_absent_does_not_break_reading(installation, drop_reference):
    catalog = installation / "plugins/catalog.toml"
    shutil.rmtree(installation / "plugins/todo")
    if drop_reference:
        catalog.write_text(catalog.read_text().replace('"builtin.todo", ', ""))
    invoke(installation, """
async def run():
    Path("marker").write_text("synthetic-content")
    assert "builtin.todo" not in PACKAGES
    assert "todo" in COMMAND_NAMES
    agent = await AgentBuilder.build(replace(config, preset="minimal"))
    async with agent.turn([]) as caps:
        assert caps.registry.names() == ["read"]
        assert "/todo" not in visible_commands(caps.config)
        result = await caps.registry.get("read").execute(path="marker")
        assert result.ok and "synthetic-content" in result.content
    try:
        await AgentBuilder.build(replace(config, enabled_plugins=("builtin.todo",)))
    except ValueError as exc:
        assert "builtin.todo" in str(exc)
    else:
        raise AssertionError("missing required plugin accepted")
    assert not any(k.startswith("coding_agent.plugins.todo") for k in sys.modules)

asyncio.run(run())
""")


def test_new_name_uses_only_its_package_and_composition(installation):
    catalog = installation / "plugins/catalog.toml"
    catalog.write_text(catalog.read_text().replace("plugins = [", 'plugins = ["builtin.echo_sample", ', 1))
    (installation / "bundles/sample.toml").write_text(
        'includes = ["base"]\nplugins = ["builtin.echo_sample", "builtin.echo_sample"]\n')
    plugin = installation / "plugins/echo_sample"
    plugin.mkdir()
    (plugin / "__init__.py").touch()
    (plugin / "plugin.toml").write_text("""
id = "builtin.echo_sample"
version = "1.0"
api_version = 1
entry = "plugin.py:register"
capabilities = ["tools", "commands", "prompts"]
tools = ["echo_sample"]
commands = ["/echo_sample"]
requires = []
optional = []
provides = []
explicit = true
[help]
"/echo_sample" = "Sample command"
""")
    (plugin / "plugin.py").write_text("""
from agent_core.tools import Tool, ToolResult

async def execute():
    return ToolResult(True, "sample response")

def register(ctx):
    if ctx.tools:
        schema = {"type": "object", "properties": {}}
        ctx.tools.register(Tool("echo_sample", "Sample", schema, execute), summary="Sample", guidance="")
    if ctx.commands:
        ctx.commands.register("echo_sample", "Sample command", lambda args, fact: (None, "sample command", None))
    if ctx.prompts:
        ctx.prompts.register("guide", "Sample prompt", order=19)
""")
    invoke(installation, """
from coding_agent.host.commands import dispatch

async def run():
    name = "builtin.echo_sample"
    profile = HarnessProfile(bundles=("sample",))
    base = replace(config, harness=profile)
    off = await AgentBuilder.build(base)
    async with off.turn([]) as caps:
        assert "echo_sample" not in caps.registry.names()
        assert "/echo_sample" not in visible_commands(caps.config)
    assert "coding_agent.plugins.echo_sample.plugin" not in sys.modules
    enabled = await AgentBuilder.build(replace(base, enabled_plugins=(name,)))
    async with enabled.turn([]) as caps:
        assert caps.registry.names() == ["echo_sample"]
        assert caps.preview.text.count("Sample prompt") == 1
        assert dispatch("/echo_sample", [], caps.config, None, None)[1] == "sample command"
        borrowed = caps.registry.get("echo_sample").execute
        assert (await borrowed()).content == "sample response"
    assert not (await borrowed()).ok

asyncio.run(run())
""")


def test_unavailable_private_commands_never_enter_chat_or_queues(installation):
    for key in ("memory", "knowledge"):
        shutil.rmtree(installation / "plugins" / key)
    invoke(installation, r"""
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.entry.run_input import RunInput

class Prompt:
    commands = iter(["/memory add\nprivate", "/knowledge ask\nprivate", "/mcp", "/mcp tools", "/exit"])

    async def prompt_async(self, **kwargs):
        return next(self.commands)

async def rejected(*args, **kwargs):
    raise AssertionError("local text was sent")

chat.ChatModels.refresh = lambda *a, **kw: asyncio.sleep(0)
chat.new_prompt = Prompt
chat.run_task = rejected
asyncio.run(chat.chat(replace(config, preset="minimal")))
assert "coding_agent.plugins.mcp.plugin" not in sys.modules
queue = RunInput()
for prefix in ("/steer", "/follow"):
    for command in ("/memory add", "/knowledge ask"):
        queue.accept(prefix + " " + command + "\nprivate")
assert not queue.steering and not queue.followups
""")


def test_model_test_root_rejects_checkout_rules_before_requests(tmp_path):
    from tests.conftest import check_live_root

    (tmp_path / ".git").mkdir()
    (tmp_path / ".AGENTS.md").write_text("private checkout instructions")
    synthetic = tmp_path / "output" / "session-tests"
    synthetic.mkdir(parents=True)
    with pytest.raises(ValueError, match="上级项目规则"):
        check_live_root(synthetic)
    (synthetic.parent / ".git").mkdir()
    check_live_root(synthetic)
    (synthetic / "AGENTS.md").write_text("temporary root instructions")
    with pytest.raises(ValueError, match="上级项目规则"):
        check_live_root(synthetic)


def test_absent_shell_preserves_read_and_hides_factory(installation):
    shutil.rmtree(installation / "plugins/shell")
    invoke(installation, """
from coding_agent.host import tools

async def run():
    assert "builtin.shell" not in PACKAGES
    assert not hasattr(tools, "create_bash_tool")
    agent = await AgentBuilder.build(replace(config, preset="minimal"))
    async with agent.turn([]) as caps:
        assert caps.registry.names() == ["read"]
    assert not any(key.startswith("coding_agent.plugins.shell") for key in sys.modules)

asyncio.run(run())
""")
