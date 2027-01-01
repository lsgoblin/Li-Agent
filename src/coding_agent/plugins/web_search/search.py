"""Search providers use the host transport exclusively. Never fall back to another engine."""

import asyncio
from dataclasses import dataclass
import json
import os
from typing import Protocol
from urllib.parse import parse_qs, urljoin, urlsplit

from coding_agent.host.web import Response, WebError, number, url_parts
from coding_agent.host.web_output import Output, clean


@dataclass(frozen=True)
class Hit:
    title: str
    url: str
    snippet: str


class Provider(Protocol):
    async def search(self, net, query: str, count: int) -> list[Hit]: ...


def normalize(title, url, snippet, *, secret=""):
    if not isinstance(url, str) or not isinstance(title, str) or not title.strip():
        return None
    try:
        parts = url_parts(url)
    except WebError:
        return None
    title = " ".join(clean(title).split())
    snippet = " ".join(clean(snippet).split()) if isinstance(snippet, str) else ""
    if not title or (secret and secret in url):
        return None
    if secret:
        title = title.replace(secret, "[redacted]")
        snippet = snippet.replace(secret, "[redacted]")
    return Hit(title[:200], parts._replace(fragment="", netloc=parts.netloc.lower()).geturl(), snippet[:600])


def check_response(response: Response):
    if response.status in (202, 403, 429):
        raise WebError(f"搜索受限或需要验证（HTTP {response.status}），请稍后再试或检查额度。")
    if response.status != 200:
        raise WebError(f"搜索服务返回 HTTP {response.status}，请核对服务和凭据。")


class DuckDuckGo:
    endpoint = "https://html.duckduckgo.com/html/"

    async def search(self, net, query, count):
        response = await net.request(self.endpoint, method="POST", headers={"Accept": "text/html"},
                                     data={"q": query, "b": ""})
        check_response(response)
        return await asyncio.to_thread(self.parse, response.text(), count)

    def parse(self, text, count):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(text, "html.parser")
        if soup.select_one("#challenge-form, .anomaly-modal, form[action*='anomaly']"):
            raise WebError("DuckDuckGo 要求验证，请稍后再试。")
        result = []
        for item in soup.select(".result:not(.result--ad)"):
            link = item.select_one("a.result__a[href]")
            if link is None:
                continue
            try:
                url = urljoin(self.endpoint, link["href"])
                target = urlsplit(url)
                if target.hostname in ("duckduckgo.com", "html.duckduckgo.com"):
                    if target.path == "/y.js":
                        continue
                    if target.path == "/l/":
                        url = parse_qs(target.query).get("uddg", [""])[0]
            except ValueError:
                continue
            snippet = item.select_one(".result__snippet")
            hit = normalize(link.get_text(" "), url, snippet.get_text(" ") if snippet else "")
            if hit:
                result.append(hit)
            if len(result) == count:
                break
        if not result and not soup.select_one(".no-results, .result--no-result"):
            raise WebError("DuckDuckGo 未返回可识别结果，可能受限或页面已变化。")
        return result


@dataclass(frozen=True)
class SearchAPI:
    endpoint: str
    variable: str
    count_field: str
    summary_field: str

    async def search(self, net, query, count):
        key = os.getenv(self.variable, "").strip()
        if not key:
            raise WebError(f"缺少独立搜索凭据 {self.variable}，未发送请求。")
        if not key.isascii() or not key.isprintable() or key.startswith("REPLACE_WITH_"):
            raise WebError(f"独立搜索凭据 {self.variable} 格式无效，未发送请求。")
        if (key in (net.config.api_key.strip(), os.getenv("AGENT_API_KEY", "").strip())
                or any(key == entry.key.strip() for entry in net.config.providers.values())):
            raise WebError("请使用与模型密钥不同的搜索凭据。")
        response = await net.request(self.endpoint, method="POST", headers={"Authorization": "Bearer " + key},
                                     json={"query": query, self.count_field: count})
        check_response(response)
        try:
            rows = json.loads(response.text())["results"]
            if not isinstance(rows, list):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise WebError("搜索服务返回格式无效。") from None
        return [hit for row in rows[:count] if isinstance(row, dict) and
                (hit := normalize(row.get("title"), row.get("url"), row.get(self.summary_field), secret=key))]


PROVIDERS: dict[str, Provider] = {
    "duckduckgo": DuckDuckGo(),
    "tavily": SearchAPI("https://api.tavily.com/search", "LI_AGENT_TAVILY_SEARCH_KEY", "max_results", "content"),
    "deepseek": SearchAPI("https://api.deepseek.com/v1/tools/search", "LI_AGENT_DEEPSEEK_SEARCH_KEY", "count", "summary"),
}


def rank(batches):
    # Reciprocal rank fusion rewards agreement, preserving input order for equal scores.
    hits, scores = {}, {}
    for batch in batches:
        seen = set()
        for position, hit in enumerate(batch, 1):
            parts = urlsplit(hit.url)
            key = parts._replace(path=parts.path or "/")
            if key in seen:
                continue
            seen.add(key)
            hits.setdefault(key, hit)
            scores[key] = scores.get(key, 0) + 1 / (60 + position)
    return [hits[key] for key in sorted(hits, key=scores.get, reverse=True)]


class Search:
    required = ["query"]
    properties = {"query": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"},
                                                            "minItems": 1, "maxItems": 5}]},
                  "limit": {"type": "integer", "minimum": 1, "maximum": 10}}
    summary = "Search the web for one query or up to five queries. Returns ranked sources."
    guidance = "Cite numbered source URLs and verify important claims against the linked pages."
    install = "uv sync --extra web"

    def __init__(self, net):
        self.net = net

    async def run(self, query, limit=5):
        count = number(limit, 1, 10, "limit")
        queries = [query] if isinstance(query, str) else query
        if (not isinstance(queries, list) or not 1 <= len(queries) <= 5 or
                not all(isinstance(q, str) and q.strip() and len(q) <= 512 for q in queries)):
            raise WebError("请提供 1～5 个非空查询，每个最多 512 字。")
        name = self.net.options.get("provider", "duckduckgo")
        if not isinstance(name, str) or name not in PROVIDERS:
            raise WebError("搜索 provider 无效，支持 duckduckgo、tavily、deepseek。")
        gate = asyncio.Semaphore(self.net.limit("concurrency", 2, 5))

        async def search_one(term):
            async with gate:
                return await PROVIDERS[name].search(self.net, term, count)

        results = await asyncio.gather(*(search_one(q) for q in dict.fromkeys(q.strip() for q in queries)),
                                       return_exceptions=True)
        batches, errors = [], []
        for index, result in enumerate(results, 1):
            if isinstance(result, list):
                batches.append(result)
            elif isinstance(result, (WebError, TimeoutError, ConnectionError)):
                reason = str(result) if isinstance(result, WebError) else (
                    "搜索超时。" if isinstance(result, TimeoutError) else "搜索网络连接失败。")
                errors.append(f"查询 {index} 失败，{reason}")
            else:
                raise result
        if not batches:
            raise WebError(" ".join(errors))
        lines = [f"[{i}] {hit.title}  {hit.url}\n{hit.snippet}"
                 for i, hit in enumerate(rank(batches)[:count], 1)]
        return Output("\n".join(errors + (lines or ["未找到结果。"])), name, whole_lines=True)
