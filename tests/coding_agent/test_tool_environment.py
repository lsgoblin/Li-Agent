"""工具子进程只用临时目录和合成凭据。"""

import asyncio
import json
import os

import pytest

from coding_agent.host.config import Config
from coding_agent.core.shell.bash_options import BashOptions
from coding_agent.harness.tool_registry import build_default_registry
from coding_agent.plugins.shell.bash import create_bash_tool
from coding_agent.plugins.search import discovery
from coding_agent.core.shell.bash_options import context_binding, resolve_context


CREDENTIALS = (
    "AGENT_API_KEY", "AGENT_RPC_TOKEN", "LI_AGENT_TAVILY_SEARCH_KEY",
    "LI_AGENT_DEEPSEEK_SEARCH_KEY", "CUSTOM_PROVIDER",
)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    for name in CREDENTIALS:
        monkeypatch.setenv(name, "synthetic-" + name)
    monkeypatch.setenv("BUILD_LABEL", "build-ok")
    path = tmp_path / ".coding-agent" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"providers": {"demo": {"apiKeyEnv": "CUSTOM_PROVIDER"}}}))
    return path


async def test_real_bash_excludes_credentials_and_preserves_build_env(tmp_path, settings):
    checks = " && ".join('[[ -z ${' + name + '+x} ]]' for name in CREDENTIALS)
    result = await create_bash_tool(str(tmp_path)).execute(checks + ' && printf %s "$BUILD_LABEL"')
    assert result.ok and result.meta["output"] == "build-ok"
    assert all(os.environ[name] == "synthetic-" + name for name in CREDENTIALS)


async def test_hook_and_approval_use_filtered_snapshot(tmp_path, settings, monkeypatch):
    def hook(context):
        assert not set(CREDENTIALS).intersection(context["env"])
        context["env"].update(AGENT_API_KEY="synthetic-hook", CUSTOM_PROVIDER="synthetic-provider")
        return context

    options = BashOptions(spawn_hook=hook, spawn_hook_is_pure=True)

    async def binding():
        context = await resolve_context("echo hello", tmp_path, options)
        assert not set(CREDENTIALS).intersection(context["env"])
        return context_binding(context, options)

    original = await binding()
    monkeypatch.setenv("CUSTOM_PROVIDER", "rotated")
    assert original == await binding()
    monkeypatch.setenv("BUILD_LABEL", "new-label")
    assert original != await binding()


async def test_unreadable_settings_never_start_bash(tmp_path, settings):
    settings.write_text("{")
    marker = tmp_path / "started"
    result = await create_bash_tool(str(tmp_path)).execute("touch started")
    assert not result.ok and not marker.exists()


@pytest.mark.parametrize(("name", "pattern"), [("grep", "build"), ("find", "*.txt")])
async def test_search_process_does_not_inherit_host_env(tmp_path, settings, monkeypatch, name, pattern):
    try:
        discovery._rg_path()
    except FileNotFoundError:
        pytest.skip("需要 rg")
    (tmp_path / "test.txt").write_text("build")
    launch = asyncio.create_subprocess_exec
    observed = []

    async def observe(*args, **kwargs):
        observed.append(kwargs.get("env"))
        return await launch(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", observe)
    tool = build_default_registry(str(tmp_path), discovery_tools=True).get(name)
    result = await tool.execute(pattern)
    assert result.ok and "test.txt" in result.content
    assert len(observed) == 1 and observed[0] is not None
    assert not set((*CREDENTIALS, "BUILD_LABEL")).intersection(observed[0])


async def test_invalid_reference_blocks_execution_but_export_still_redacts(tmp_path, settings):
    settings.write_text(json.dumps({"providers": {"bad": {}, "demo": {"apiKeyEnv": "CUSTOM_PROVIDER"}}}))
    result = await create_bash_tool(str(tmp_path)).execute("echo unused")
    assert not result.ok and "apiKeyEnv" in result.content
    secrets = Config.export_secrets_from_env()
    assert all(os.environ[name] in secrets for name in CREDENTIALS)
