"""Bounded GET, article extraction and turn-local cache."""

import asyncio
import os
import re
import sys
from pathlib import Path
from time import monotonic
from urllib.parse import urljoin

from coding_agent.host.web import WebError, url_parts
from coding_agent.host.web_output import Output


def html(text, url, fmt):
    from bs4 import BeautifulSoup
    from markdownify import markdownify

    soup = BeautifulSoup(text, "html.parser")
    for node in soup.select('script,style,noscript,template,svg,nav,footer,aside,iframe,form,'
                            '[hidden],[aria-hidden="true"],[role="navigation"]'):
        node.decompose()
    # Removing a parent also clears its children's attributes.
    for node in reversed(soup.select("[style]")):
        if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", node.get("style", ""), re.I):
            node.decompose()
    article = soup.find("article") or soup.find("main") or soup.find(role="main") or soup.body or soup
    if fmt == "text":
        return article.get_text(" ", strip=True)
    for link in article.select("a[href], img[src]"):
        key = "href" if link.name == "a" else "src"
        try:
            absolute = urljoin(url, link[key])
            url_parts(absolute)
            link[key] = absolute
        except (ValueError, WebError):
            del link[key]
    return markdownify(str(article), heading_style="ATX", bullets="-").strip()


async def pdf(data):
    from importlib.util import find_spec
    if not find_spec("pypdf"):
        raise WebError("读取 PDF 需要 uv sync --extra web --extra pdf。")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(Path(__file__).with_name("pdf_worker.py")),
        env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        async with asyncio.timeout(8):
            out, _ = await proc.communicate(data)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not out.strip():
        raise WebError("PDF 加密、损坏、超限或无可提取文字，未进行 OCR。")
    return out.decode("utf-8", "replace")


class Fetch:
    required = ["url"]
    properties = {"url": {"type": "string"}, "format": {"type": "string", "enum": ["markdown", "text"]}}
    summary = "Read a known HTTP(S) page or document as Markdown or plain text."
    guidance = "Cite the final URL. Use browser for interactive pages if available."
    install = "uv sync --extra web"

    def __init__(self, net):
        self.net = net
        self.cache = {}

    async def get(self, url):
        retries = self.net.limit("retries", 1, 3, 0)
        for attempt in range(retries + 1):
            try:
                response = await self.net.request(url)
                if response.status not in (408, 500, 502, 503, 504) or attempt == retries:
                    return response
            except (TimeoutError, ConnectionError):
                if attempt == retries:
                    raise
            await asyncio.sleep(0.15 * 2 ** attempt)

    async def run(self, url, format="markdown"):
        self.net.target(url)
        if format not in ("markdown", "text"):
            raise WebError("format 仅支持 markdown 或 text。")
        key = (url, format)
        ttl = self.net.limit("cache_seconds", 60, 3600, 0)
        if key in self.cache:
            expiry, final, body = self.cache[key]
            if expiry > monotonic():
                self.net.target(final)
                return Output(body, final, cached=True)
        for hop in range(6):
            res = await self.get(url)
            cc = res.headers.get("cache-control", "").lower()
            if any(x in cc for x in ("no-store", "no-cache", "private")) or "set-cookie" in res.headers:
                ttl = 0
            for age in re.findall(r'\bmax-age\s*=\s*"?(\d+)', cc):
                ttl = min(ttl, int(age)) if len(age) <= 10 else 0
            if res.status not in (301, 302, 303, 307, 308):
                break
            if not res.headers.get("location"):
                raise WebError("重定向缺少目标。")
            url = self.net.redirect(url, res.headers["location"])
        else:
            raise WebError("重定向超过 5 次。")
        if not 200 <= res.status < 300:
            raise WebError(f"HTTP {res.status}" + ("，请求受限，请稍后再试。" if res.status == 429 else "。"))
        mime = res.headers.get("content-type", "").split(";")[0].lower()
        if mime == "application/pdf" or res.data.startswith(b"%PDF-"):
            body = await pdf(res.data)
        elif mime in ("text/html", "application/xhtml+xml"):
            body = await asyncio.to_thread(html, res.text(), url, format)
        elif mime.startswith("text/") or mime in ("application/json", "application/xml", ""):
            body = res.text()
        else:
            raise WebError("不支持此文档类型。")
        if ttl and len(body) <= 256_000:
            if len(self.cache) >= 16:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (monotonic() + ttl, url, body)
        return Output(body, url)
