import sys
from dataclasses import replace

import pytest

from coding_agent.harness.builder import AgentBuilder
from coding_agent.plugin_runtime.network import WEB_TOOLS
from .conftest import build


@pytest.mark.parametrize("name", WEB_TOOLS)
async def test_default_disabled_and_independent(host, name):
    agent = await AgentBuilder.build(host)
    async with agent.turn([]) as caps:
        assert not set(WEB_TOOLS).intersection(caps.registry.names())
    agent = await build(host, name)
    async with agent.turn([]) as caps:
        assert set(WEB_TOOLS).intersection(caps.registry.names()) == {name}
        assert caps.tool_info[name].source == "builtin." + name
    agent = await build(replace(host, plan_mode=True), name)
    async with agent.turn([]) as caps:
        assert name not in caps.registry.names()


async def test_missing_packages_and_invalid_provider(host, monkeypatch):
    from coding_agent.plugins.browser import browser
    monkeypatch.setattr(browser, "find_spec", lambda _: None)
    agent = await build(host, "browser")
    async with agent.turn([]) as caps:
        result = await caps.registry.get("browser").execute(action="status")
        assert not result.ok and "playwright install" in result.content
    monkeypatch.setitem(sys.modules, "aiohttp", None)
    agent = await build(host, "web_fetch", domains=["example.org"])
    async with agent.turn([]) as caps:
        result = await caps.registry.get("web_fetch").execute(url="https://example.org")
        assert not result.ok and "--extra web" in result.content
    agent = await build(host, "web_search", provider="auto")
    async with agent.turn([]) as caps:
        result = await caps.registry.get("web_search").execute(query="test")
        assert not result.ok and result.meta["requests"] == 0
