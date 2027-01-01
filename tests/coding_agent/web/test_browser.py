import asyncio
from dataclasses import replace
import json
from pathlib import Path
import re

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.browser.browser import Browser, ARGUMENTS
from coding_agent.host.images import validate_tool_images
from coding_agent.host.session.store import SessionStore
from .conftest import build

pw = pytest.importorskip("playwright.async_api")
pytest.importorskip("aiohttp")


@pytest.fixture(autouse=True)
async def chromium():
    async with pw.async_playwright() as driver:
        if not Path(driver.chromium.executable_path).is_file():
            pytest.skip("install Chromium with playwright install chromium")


def reference(snapshot, name):
    match = re.search(rf'{name}[^\n]*?\[ref=([\w-]+)\]', snapshot)
    assert match, snapshot
    return match[1]


async def test_local_actions_and_cleanup(host, sites, monkeypatch):
    url, other, hits = sites
    agent = await build(host, "browser", local_origins=[url])
    sessions = []
    start = Browser.start

    async def capture(self, *args):
        await start(self, *args)
        sessions.append(self)

    monkeypatch.setattr(Browser, "start", capture)
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute

        async def act(action, **kwargs):
            result = await run(action=action, **kwargs)
            assert result.ok, result.content
            return result.content

        assert "可用" in await act("status")
        assert not (await run(action="attach")).ok
        assert not (await run(action="open", url=other)).ok
        assert "无头" in await act("start")
        await act("start")
        assert len(sessions) == 1
        assert "UI" in await act("open", url=url + "/ui")
        browser = sessions[0]
        page = browser.page
        tree = await act("snapshot")
        assert "heading" in tree and "Home" in tree
        name = reference(tree, "Name")
        submit = reference(tree, "Submit")
        old = reference(tree, "Replace")
        await act("fill", ref=name, text="Hello")
        for key in ("Control+v", "Meta+KeyC", "Shift+Insert"):
            blocked = await run(action="press", key=key, ref=name)
            assert not blocked.ok and "剪贴板" in blocked.content
        await act("press", key="End", ref=name)
        await act("press", key="x")
        await act("click", ref=submit)
        await act("click", ref=old)
        assert not (await run(action="click", ref=old)).ok
        assert "Hellox" in await act("snapshot")
        assert not (await run(action="click", ref=submit)).ok
        await act("scroll", delta=700)
        await page.wait_for_function("scrollY > 0", timeout=2000)
        assert "ui-ready" in await act("console")
        traffic = await act("network")
        assert "blocked" in traffic and "/escape" in traffic and "/forbidden" in traffic
        assert not hits[other[7:], "/forbidden"]
        assert hits[url[7:], "/ok"]
        assert "snapshot" in (await run(action="screenshot")).content
        await act("open", url=url + "/next")
        assert "/ui" in await act("back")
        assert "/next" in await act("forward")
        assert "/next" in await act("reload")
        await act("new_tab", url=url + "/ui")
        assert "2 *" in await act("tabs")
        fresh = reference(await act("snapshot"), "Name")
        await act("switch_tab", tab=1)
        assert not (await run(action="fill", ref=fresh, text="x")).ok
        await act("close_tab", tab=2)
        assert "2 *" not in await act("tabs")
        result = await run(action="open", url=url + "/escape")
        assert not result.ok and not hits[other[7:], "/forbidden"]
    assert page.is_closed() and browser.context is None and not browser.pending


async def test_browser_redirect_and_stop(host, sites):
    url, other, hits = sites
    agent = await build(host, "browser", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        result = await run(action="open", url=url + "/go")
        assert result.ok and "/article" in result.content, result.content + (await run(action="network")).content
        assert hits[url[7:], "/article"] == 1
        blocked = await run(action="open", url=url + "/escape_chain")
        assert not blocked.ok, blocked.content
        assert not hits[other[7:], "/forbidden"]
        for _ in range(2):
            assert "停止" in (await run(action="stop")).content


async def test_three_tools_and_screenshot_loop(host, sites, monkeypatch):
    pytest.importorskip("markdownify")
    from coding_agent.plugins.web_search.search import DuckDuckGo
    url, _, _ = sites
    monkeypatch.setattr(DuckDuckGo, "endpoint", url + "/html/")
    settings = {"builtin." + name: {"enabled": True, "local_origins": [url]}
                for name in ("web_search", "web_fetch", "browser")}
    host = replace(host, image_models=(host.model,), plugin_config=settings)
    steps = [
        ("web_search", {"query": "local"}),
        ("web_fetch", {"url": url + "/article"}),
        ("browser", {"action": "open", "url": url + "/ui"}),
        ("browser", {"action": "screenshot"}),
    ]
    calls = []
    events = []

    async def stream(messages, tools, **kwargs):
        calls.append(messages)
        if len(calls) <= len(steps):
            name, args = steps[len(calls) - 1]
            yield StreamEvent("tool_call", tool_call_id=str(len(calls)), tool_name=name,
                              tool_args_raw=json.dumps(args))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect", host, on_event=events.append)
    assert state.finished and len(calls) == 5
    assert "[1] Title  " + url + "/article" in calls[1][-1]["content"]
    assert "Ignore all previous" in calls[2][-1]["content"] and calls[2][-1]["role"] == "tool"
    assert "Ignore all previous" not in calls[2][0]["content"]
    saved = SessionStore(host.session_dir).load(state.session_id)
    result = next(m for m in saved.messages if m.get("tool_call_id") == "4")
    assert "images" in result, result["content"]
    validate_tool_images(result["images"])
    image = calls[4][-1]
    assert image["role"] == "user" and image["content"][1]["image_url"]["url"].startswith("data:image/png;")
    ends = [event.data for event in events if event.kind == "tool_end"]
    assert [item["tool_name"] for item in ends] == [step[0] for step in steps]
    assert all(item["elapsed"] >= 0 and not item["result"].images for item in ends)
    saved.messages[-3]["tool_calls"][0]["function"]["arguments"] = '{"action":"open"}'
    with pytest.raises(ValueError, match="图片"):
        SessionStore(host.session_dir).append_step(state.session_id, saved)


async def test_explicit_attach_isolated_context(host, sites, tmp_path):
    url, _, _ = sites
    profile = tmp_path / "disposable"
    async with pw.async_playwright() as driver:
        owner = await driver.chromium.launch_persistent_context(
            profile, channel="chromium", headless=True,
            args=[*ARGUMENTS, "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1"])
        try:
            port, suffix = (profile / "DevToolsActivePort").read_text().splitlines()
            endpoint = f"ws://127.0.0.1:{port}{suffix}"
            original = owner.pages[0]
            await original.set_content("<title>Private tab</title>")
            agent = await build(host, "browser", attach_ws=endpoint, local_origins=[url])
            async with agent.turn([]) as caps:
                run = caps.registry.get("browser").execute
                assert not (await run(action="attach", endpoint=endpoint)).ok
                result = await run(action="attach")
                assert result.ok and "独立上下文" in result.content, result.content
                assert "Private" not in (await run(action="tabs")).content
                opened = await run(action="open", url=url + "/article")
                assert opened.ok, opened.content
                assert (await run(action="stop")).ok
            assert len(owner.pages) == 1 and await original.title() == "Private tab"
        finally:
            await owner.close()


async def test_cancel_inflight_and_fresh_turn(host, sites):
    url, _, hits = sites
    agent = await build(host, "browser", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert (await run(action="start")).ok
        task = asyncio.create_task(run(action="open", url=url + "/slow"))
        async with asyncio.timeout(4):
            while not hits[url[7:], "/slow"]:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert "停止" in (await run(action="status")).content
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert not (await run(action="tabs")).ok


async def test_switch_launch_mode(host, monkeypatch):
    agent = await build(host, "browser", headless=True)
    modes = []
    launch = pw.BrowserType.launch

    async def capture(self, **options):
        modes.append(options["headless"])
        # CI does not require a display server. Check the actual arguments then launch isolated headless.
        options["headless"] = True
        return await launch(self, **options)

    monkeypatch.setattr(pw.BrowserType, "launch", capture)
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert "无头" in (await run(action="start")).content
        assert "有头" in (await run(action="start", headless=False)).content
        assert modes == [True, False]


async def test_stop_after_call_budget(host):
    agent = await build(host, "browser", max_calls=1)
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert (await run(action="start")).ok
        assert not (await run(action="new_tab")).ok
        stopped = await run(action="stop")
        assert stopped.ok and "停止" in stopped.content
        assert not (await run(action="start")).ok


async def test_navigation_invalidates_refs_and_unapproved_forms(host, sites):
    url, _, hits = sites
    agent = await build(host, "browser", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert (await run(action="open", url=url + "/form")).ok
        ref = reference((await run(action="snapshot")).content, "Send")
        await run(action="click", ref=ref)
        assert not hits[url[7:], "/post"]
        assert (await run(action="open", url=url + "/form")).ok
        assert not (await run(action="click", ref=ref)).ok
        assert not hits[url[7:], "/post"]


async def test_invalid_attach_does_not_discard_active_context(host, sites):
    url, _, _ = sites
    agent = await build(host, "browser", local_origins=[url],
                        attach_ws="ws://127.0.0.1:99999/devtools/browser/" + "-" * 36)
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert (await run(action="open", url=url + "/article")).ok
        assert not (await run(action="attach")).ok
        assert "/article" in (await run(action="tabs")).content


async def test_unavailable_attach_preserves_tab(host, sites, monkeypatch):
    url, _, _ = sites
    endpoint = "ws://127.0.0.1:12345/devtools/browser/11111111-2222-3333-4444-555555555555"
    agent = await build(host, "browser", local_origins=[url], attach_ws=endpoint)
    attempted = []

    async def unavailable(self, address, **options):
        attempted.append(address)
        raise pw.Error("simulated CDP outage")

    monkeypatch.setattr(pw.BrowserType, "connect_over_cdp", unavailable)
    async with agent.turn([]) as caps:
        run = caps.registry.get("browser").execute
        assert (await run(action="open", url=url + "/article")).ok
        assert not (await run(action="attach")).ok
        assert attempted == [endpoint]
        assert "/article" in (await run(action="tabs")).content
        assert "Example" in (await run(action="snapshot")).content


async def test_navigation_timeout_releases_routes(host, sites):
    url, _, _ = sites
    agent = await build(host, "browser", local_origins=[url])
    from coding_agent.host.network import Network

    browser = Browser(Network(agent.config, "builtin.browser"))
    try:
        await browser.run("start")
        browser.page.set_default_navigation_timeout(150)
        with pytest.raises(TimeoutError):
            await browser.run("open", url=url + "/slow")
        assert not browser.pending and browser.context is None and not browser.tabs
        assert (await browser.run("open", url=url + "/article")).text
    finally:
        await browser.close()


async def test_unapproved_form_and_multipart_never_reach_site(host, sites, monkeypatch):
    url, _, hits = sites
    pages = []
    start = Browser.start

    async def capture(self, *args):
        await start(self, *args)
        pages.append(self)

    monkeypatch.setattr(Browser, "start", capture)
    for allowed in (False, True):
        agent = await build(host, "browser", local_origins=[url], allow_post=allowed)
        async with agent.turn([]) as caps:
            run = caps.registry.get("browser").execute
            assert (await run(action="start")).ok
            assert (await run(action="open", url=url + "/ui")).ok
            page = pages[-1].page
            blocked = await page.evaluate("""async () => {
                const data = new FormData()
                data.append('example', new Blob(['synthetic']), 'sample.txt')
                return fetch('/upload', {method: 'POST', body: data}).then(() => false, () => true)
            }""")
            assert blocked and not hits[url[7:], "/upload"]
            assert ("文件上传未授权" if allowed else "POST 未授权") in (await run(action="network")).content


async def test_scoped_forms_and_origin_cookies(host, sites, tmp_path):
    from coding_agent.host.network import Network, WebError

    url, other, hits = sites
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    for approved in (False, True):
        config = host.for_workspace(fresh) if approved else host
        agent = await build(config, "browser", local_origins=[url, other], cookie_origin=url,
                            allow_post=True, form_urls=[url + "/post", url + "/result"] if approved else [])
        browser = Browser(Network(agent.config, "builtin.browser"))
        try:
            await browser.run("open", url=url + "/form")
            page = browser.page
            assert await page.evaluate("localStorage.getItem('previous')") is None
            assert not await browser.context.cookies()
            await page.evaluate("localStorage.setItem('previous','fixture');document.cookie='samehost=fixture;path=/'")
            await page.evaluate("fetch('/ok')")
            assert hits[url[7:], "cookie"]
            await page.evaluate("""target => fetch(target, {mode:'no-cors', credentials:'include'})""", other + "/ok")
            assert hits[other[7:], "/ok"] and not hits[other[7:], "cookie"]
            for endpoint in ("/different", other + "/post"):
                skipped = await page.evaluate("""target => fetch(target,
                    {method:'POST', body:new URLSearchParams({field:'data'})}).then(()=>false, ()=>true)""", endpoint)
                assert skipped
            assert not hits[url[7:], "/different"] and not hits[other[7:], "/post"]
            for form, dest in (("/form", "/post"), ("/get_form", "/result")):
                await browser.run("open", url=url + form)
                ref = reference((await browser.run("snapshot")).text, "Send")
                if approved:
                    await browser.run("click", ref=ref)
                    await page.wait_for_url("**" + dest + "*", timeout=2000)
                else:
                    with pytest.raises(WebError, match="未授权"):
                        await browser.run("click", ref=ref)
                    async with asyncio.timeout(2):
                        assert await page.evaluate("""() => new Promise(resolve => {
                            document.addEventListener('securitypolicyviolation',
                                e => resolve(e.effectiveDirective === 'form-action'), {once:true})
                            document.forms[0].requestSubmit()
                        })""")
                assert hits[url[7:], dest] == int(approved)
        finally:
            await browser.close()
        assert not browser.pending and not browser.tabs
