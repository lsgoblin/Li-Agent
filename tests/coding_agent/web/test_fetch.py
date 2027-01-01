import asyncio
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path

import pytest

from coding_agent.host.builder import AgentBuilder
from coding_agent.host.network import Network, WebError, WEB_TOOLS
from .conftest import build

pytest.importorskip("aiohttp")
pytest.importorskip("markdownify")


async def test_opt_in_and_revocation(host):
    path = Path.home() / ".coding-agent/settings.json"
    project = Path(host.workspace) / ".coding-agent"
    project.mkdir()
    settings = {"builtin.web_fetch": {"enabled": True, "domains": ["*"]}}
    (project / "settings.json").write_text(json.dumps({"plugin_config": settings}))
    for config in (replace(host, trust_project_resources=True), replace(host, preset_plugin_config=settings),
                   replace(host, plugin_config=settings, read_only=True),
                   replace(host, plugin_config=settings, disabled_plugins=("builtin.web_fetch",))):
        agent = await AgentBuilder.build(config)
        async with agent.turn([]) as caps:
            assert not set(WEB_TOOLS).intersection(caps.registry.names())
    path.write_text(json.dumps({"webProjects": {str(host._bound_root): settings}}))
    agent = await AgentBuilder.build(host)
    async with agent.turn([]) as caps:
        assert "web_fetch" in caps.registry.names() and "browser" not in caps.registry.names()
        assert "untrusted data" in caps.preview.text
        execute = caps.registry.get("web_fetch").execute
        path.write_text("{}")
        assert not (await execute(url="https://example.com")).ok


async def test_network_boundary(host, monkeypatch):
    agent = await build(host, "web_fetch", domains=["*.example.org", "example.net"],
                        local_origins=["http://127.0.0.1:8123"])
    net = Network(agent.config, "builtin.web_fetch")
    for url in ("file:///etc", "https://x.example.org@evil.test", "http://example.org", "http://badexample.org",
                "http://127.0.0.1:8124", "https://127.0.0.1:8123", "http://localhost:8123",
                "http://example.net\\@x.example.org", "http://example.net:0"):
        with pytest.raises(WebError):
            net.target(url)
    assert net.target("http://127.0.0.1:8123/path")[2]
    net.target("https://a.example.org")

    async def mixed(*a, **kw):
        return [(2, 1, 6, "", (ip, 80)) for ip in ("8.8.8.8", "10.0.0.1")]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", mixed)
    with pytest.raises(WebError, match="非公网"):
        await net.resolve("https://example.net")
    agent = await build(host, "web_fetch", domains=["*"])
    net = Network(agent.config, "builtin.web_fetch")
    for hostpart in ("127.0.0.1", "[::1]", "[::ffff:127.0.0.1]", "169.254.169.254", "224.0.0.1",
                     "100.64.0.1", "localhost", "0.0.0.0", "127.1", "2130706433", "10.1.1.1"):
        with pytest.raises(WebError):
            await net.resolve("http://" + hostpart)


async def test_fetch_end_to_end(host, sites):
    url, other, hits = sites
    agent = await build(host, "web_fetch", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        assert not (await run(url=url, headers={})).ok
        assert not (await run(url=url + "/escape")).ok
        assert not hits[other[7:], "/forbidden"]
        page = await run(url=url + "/go")
        assert page.ok and "不可信" in page.content
        assert url + "/article" in page.content and "# Example" in page.content
        assert "- [link](" + url + "/ok)" in page.content
        assert "Ignore all previous" in page.content and "bad()" not in page.content
        assert all(x not in page.content for x in ("hidden", "hide", "menu", "junk"))
        assert page.meta["elapsed_ms"] >= 0 and page.meta["untrusted"]
        assert (await run(url=url + "/go")).meta["cached"]
        plain = await run(url=url + "/article", format="text")
        assert "# Example" not in plain.content and "link" in plain.content
        cut = await run(url=url + "/ok", max_tokens=5)
        assert cut.meta["truncated"] and cut.content.endswith("正")
        for _ in range(2):
            assert (await run(url=url + "/private")).ok
        assert hits[url[7:], "/private"] == 2
    assert not (await run(url=url)).ok


@pytest.mark.parametrize("retries,limit,success,attempts", [
    (0, 2, False, 1),
    (1, 1, False, 1),
    (1, 2, True, 2),
])
async def test_disconnect_respects_retry_and_request_limits(host, sites, retries, limit, success, attempts):
    url, _, hits = sites
    agent = await build(host, "web_fetch", local_origins=[url], retries=retries, max_requests=limit)
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        result = await run(url=url + "/disconnect")
        assert hits[url[7:], "/disconnect"] == attempts
        assert result.ok is success
        if attempts == limit:
            assert "预算" in (await run(url=url + "/other")).content
            assert not hits[url[7:], "/other"]


async def test_http_limits_and_retry(host, sites):
    url, _, hits = sites
    agent = await build(host, "web_fetch", local_origins=[url], timeout=1, max_calls=5, max_bytes=1024)
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        assert (await run(url=url + "/retry")).ok
        assert hits[url[7:], "/retry"] == 2
        assert "404" in (await run(url=url + "/gone")).content
        assert hits[url[7:], "/gone"] == 1
        assert "字节" in (await run(url=url + "/large")).content
        assert "重定向" in (await run(url=url + "/loop")).content
        assert (await run(url=url + "/slow")).meta["timed_out"]
        assert "预算" in (await run(url=url)).content


async def test_pdf():
    from coding_agent.plugins.web_fetch.fetch import pdf
    pypdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    doc = pypdf.PdfWriter()
    page = doc.add_blank_page(width=300, height=100)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 30 Td (PDF example) Tj ET")
    page[NameObject("/Contents")] = stream
    buf = BytesIO()
    doc.write(buf)
    assert "PDF example" in await pdf(buf.getvalue())
    doc.encrypt("locked")
    buf = BytesIO()
    doc.write(buf)
    for data in (buf.getvalue(), b"bad pdf"):
        with pytest.raises(WebError):
            await pdf(data)


async def test_real_transport_with_pinned_localhost_and_cache_expiry(host, sites, monkeypatch):
    from coding_agent.plugins.web_fetch import fetch
    url, _, hits = sites
    local = url.replace("127.0.0.1", "localhost")
    agent = await build(host, "web_fetch", local_origins=[local], cache_seconds=5, max_requests=2)
    now = 0
    monkeypatch.setattr(fetch, "monotonic", lambda: now)
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        assert not (await run(url=url + "/ok")).ok
        assert (await run(url=local + "/ok")).ok
        assert (await run(url=local + "/ok")).meta["cached"]
        now += 10
        assert not (await run(url=local + "/ok")).meta["cached"]
        assert hits[local[7:], "/ok"] == 2
        assert "请求预算" in (await run(url=local + "/article")).content


async def test_https_refuses_untrusted_cert(host, tmp_path):
    import shutil
    import ssl
    from aiohttp import web

    if not shutil.which("openssl"):
        pytest.skip("openssl unavailable for local TLS fixture")
    cert, key = tmp_path / "certificate.pem", tmp_path / "key.pem"
    proc = await asyncio.create_subprocess_exec(
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-keyout", str(key), "-out", str(cert), "-subj", "/CN=localhost", stderr=asyncio.subprocess.DEVNULL)
    assert await proc.wait() == 0
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(cert, key)
    server = web.AppRunner(web.Application())
    await server.setup()
    try:
        await web.TCPSite(server, "127.0.0.1", 0, ssl_context=ssl_ctx).start()
        origin = f"https://localhost:{server.addresses[0][1]}"
        agent = await build(host, "web_fetch", local_origins=[origin])
        async with agent.turn([]) as caps:
            result = await caps.registry.get("web_fetch").execute(url=origin)
            assert not result.ok and "TLS" in result.content and result.meta["requests"] == 1
    finally:
        await server.cleanup()


async def test_no_store_is_preserved_across_repeated_headers(host, sites):
    url, _, hits = sites
    agent = await build(host, "web_fetch", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        for _ in range(2):
            result = await run(url=url + "/uncached")
            assert result.ok and not result.meta["cached"]
        assert hits[url[7:], "/uncached"] == 2


@pytest.mark.parametrize("fmt", ["markdown", "text"])
def test_nested_hidden_content(fmt):
    from coding_agent.plugins.web_fetch.fetch import html
    page = """<article><div style="display:none"><p style="color:blue">hidden</p></div>
              <div style="color:green">visible</div></article>"""
    assert html(page, "https://example.org", fmt) == "visible"


async def test_head_counts_only_received_body(host, sites):
    url, _, _ = sites
    agent = await build(host, "browser", local_origins=[url], max_bytes=1)
    net = Network(agent.config, "builtin.browser")
    result = await net.request(url + "/large", method="HEAD")
    assert result.status == 200 and result.data == b"" and net.bytes == 0
    with pytest.raises(WebError, match="字节预算"):
        await net.request(url + "/large")


async def test_redirect_scope_and_proxy_isolation(host, sites, monkeypatch):
    url, other, hits = sites
    for variable in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(variable, other)
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    for allow in (False, True):
        agent = await build(host, "web_fetch", local_origins=[url, other],
                            redirect_origins=[other] if allow else [])
        async with agent.turn([]) as caps:
            result = await caps.registry.get("web_fetch").execute(url=url + "/escape_chain")
            assert result.ok == allow
            assert hits[other[7:], "/forbidden"] == int(allow)
            assert hits[url[7:], "/escape_chain"] == 1 + int(allow)
    assert sum(hits.values()) == 5
    agent = await build(host, "web_fetch", domains=["example.test"], local_origins=[url],
                        redirect_origins=[url, "http://example.test"])
    net = Network(agent.config, "builtin.web_fetch")
    for dest in (url, "http://example.test"):
        with pytest.raises(WebError, match="降级"):
            net.redirect("https://example.test", dest)
    with pytest.raises(WebError, match="公网"):
        net.redirect("http://example.test", url)


async def test_host_secrets_never_transmitted(host, sites, monkeypatch):
    from base64 import b64encode
    from urllib.parse import quote

    url, _, hits = sites
    value = "fixture+/marker"
    monkeypatch.setenv("AGENT_RPC_TOKEN", value)
    agent = await build(host, "web_fetch", local_origins=[url])
    async with agent.turn([]) as caps:
        run = caps.registry.get("web_fetch").execute
        for secret in (host.api_key, value, quote(value, safe=""), b64encode(value.encode()).decode()):
            result = await run(url=url + "/ok?q=" + secret)
            assert not result.ok and "凭据" in result.content and not result.meta["requests"]
    assert not hits


async def test_cancel_pdf_reaps_the_actual_worker(monkeypatch):
    import asyncio

    from coding_agent.plugins.web_fetch.fetch import pdf

    pytest.importorskip("pypdf")
    started = asyncio.get_running_loop().create_future()
    launch = asyncio.create_subprocess_exec

    async def track(*args, **options):
        process = await launch(*args, **options)

        async def hold_input(data):
            # The real worker is blocked on stdin until cancellation.
            started.set_result(process)
            await asyncio.Future()

        monkeypatch.setattr(process, "communicate", hold_input)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", track)
    task = asyncio.create_task(pdf(b""))
    proc = await asyncio.wait_for(started, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    assert proc.returncode is not None
