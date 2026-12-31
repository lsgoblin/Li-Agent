import asyncio
import json

import pytest

from coding_agent.plugin_runtime.network import Network, Response
from .conftest import build

pytest.importorskip("bs4")


async def test_ddg_only(host, monkeypatch):
    agent = await build(host, "web_search", domains=["html.duckduckgo.com"])
    reply = Response(200, {}, b"""<div class="result">
       <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2FExample.org%2Fdocs%23frag"> Docs </a>
       <a class="result__snippet">Useful <b>info</b></a></div>
       <div class="result"><a class="result__a" href="javascript:bad()">unsafe</a></div>""")
    calls = []

    async def endpoint(net, url, **kw):
        net.target(url)
        assert url == "https://html.duckduckgo.com/html/"
        assert kw["method"] == "POST" and "Authorization" not in kw["headers"]
        calls.append(kw["data"]["q"])
        return reply

    monkeypatch.setattr(Network, "request", endpoint)
    async with agent.turn([]) as caps:
        assert "web_fetch" not in caps.registry.names()
        run = caps.registry.get("web_search").execute
        result = await run(query="docs")
        assert result.ok and "[1] Docs  https://example.org/docs" in result.content
        assert "Useful info" in result.content and "javascript" not in result.content
        for status in (429, 202):
            reply = Response(status, {}, b"not for display")
            result = await run(query="more")
            assert not result.ok and str(status) in result.content and "display" not in result.content
        assert calls == ["docs", "more", "more"]


@pytest.mark.parametrize("provider,endpoint,count,field", [
    ("deepseek", "https://api.deepseek.com/v1/tools/search", "count", "summary"),
    ("tavily", "https://api.tavily.com/search", "max_results", "content"),
])
async def test_independent_keys_and_multi_search(host, monkeypatch, provider, endpoint, count, field):
    variable = "LI_AGENT_" + provider.upper() + "_SEARCH_KEY"
    agent = await build(host, "web_search", provider=provider, domains=["*"], concurrency=2)
    active = peak = calls = 0

    async def post(net, url, **kw):
        nonlocal active, peak, calls
        net.target(url)
        assert url == endpoint and kw["headers"]["Authorization"] == "Bearer search-only"
        assert kw["json"][count] == 4
        term = kw["json"]["query"]
        calls += 1
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.02)
        active -= 1
        if term == "rate":
            return Response(429, {}, b"")
        rows = [{"title": term, "url": f"https://docs.test/{term}", field: "Snippet"},
                {"title": "common", "url": "https://docs.test/page#" + term, field: "search-only"}]
        return Response(200, {}, json.dumps({"results": rows}).encode())

    monkeypatch.setattr(Network, "request", post)
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_search").execute
        assert variable in (await run(query="go")).content
        monkeypatch.setenv(variable, host.api_key)
        assert not (await run(query="go")).ok and calls == 0
        monkeypatch.setenv(variable, "search-only")
        result = await run(query=["a", "b", "c", "a", "rate"], limit=4)
        assert calls == 4 and peak == 2 and result.ok and "429" in result.content
        assert "search-only" not in result.content and "Snippet" in result.content
        assert result.content.count("https://docs.test/page") == 1 and "[1] common" in result.content
        assert "[2] a" in result.content and "[3] b" in result.content
        assert not (await run(query=["term"] * 6)).ok
        assert not (await run(query="term", provider="duckduckgo")).ok


async def test_search_rejects_other_model_key_and_redacts_decoded_payload(host, monkeypatch):
    """The legacy model key may still be installed after switching providers."""
    agent = await build(host, "web_search", domains=["api.deepseek.com"], provider="deepseek")
    variable = "LI_AGENT_DEEPSEEK_SEARCH_KEY"
    posts = []

    async def endpoint(net, url, **kwargs):
        posts.append(url)
        return Response(200, {}, br'{"results":[{"title":"docs","url":"https://docs.test/a","summary":"review\u002donly"}]}')

    monkeypatch.setattr(Network, "request", endpoint)
    monkeypatch.setenv("AGENT_API_KEY", "other-model-fixture")
    monkeypatch.setenv(variable, "other-model-fixture")
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_search").execute
        result = await run(query="test")
        assert not result.ok and not posts
        monkeypatch.setenv(variable, "review-only")
        result = await run(query="test")
        assert result.ok and "review-only" not in result.content
        assert len(posts) == 1


async def test_search_citation_is_never_a_partial_url(host, monkeypatch):
    agent = await build(host, "web_search", domains=["html.duckduckgo.com"])

    async def endpoint(*args, **kwargs):
        return Response(200, {}, b"""<div class="result">
            <a class="result__a" href="https://docs.test/one">One</a></div>
            <div class="result"><a class="result__a" href="https://docs.test/second">Two</a></div>""")

    monkeypatch.setattr(Network, "request", endpoint)
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_search").execute
        result = await run(query="test", max_tokens=60)
        assert result.ok and result.meta["truncated"]
        assert "[1] One  https://docs.test/one" in result.content
        assert "[2]" not in result.content


def test_ranking_preserves_paths_and_queries():
    from coding_agent.plugins.web_search.search import Hit, rank
    addresses = ["https://docs.test", "https://docs.test/", "https://docs.test/p", "https://docs.test/p/",
                 "https://docs.test/?q=p", "https://docs.test/?q=p/"]
    hits = [Hit("Title", url, "") for url in addresses]
    assert rank([hits]) == [hits[0], *hits[2:]]
