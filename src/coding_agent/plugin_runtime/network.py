"""Host policy and the only HTTP transport for the built-in web tools."""

import asyncio
import ipaddress
import re
import socket
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from ..config import read_settings
from .context import same_config

WEB_TOOLS = ("web_fetch", "web_search", "browser")
WEB_PLUGINS = tuple("builtin." + name for name in WEB_TOOLS)
LOCAL_RANGES = tuple(map(ipaddress.ip_network, (
    "127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
)))


class WebError(Exception):
    """Only fixed, non-sensitive messages may be shown to the model."""


def web_settings(config, plugin):
    # Project files and presets can restrict tool selection, never grant network access.
    config.check_workspace_binding()
    if plugin in config.plugin_config:
        return deepcopy(config.plugin_config[plugin])
    path = Path.home() / ".coding-agent/settings.json"
    projects = read_settings(path).get("webProjects", {})
    if isinstance(projects, dict):
        project = projects.get(str(config._bound_root))
        if isinstance(project, dict) and isinstance(project.get(plugin), dict):
            return project[plugin]
    return {}


def enabled(config, plugin):
    try:
        return web_settings(config, plugin).get("enabled") is True
    except (ValueError, OSError):
        return False


def number(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise WebError(f"{name} 应为 {minimum}～{maximum} 的整数。")
    return value


def url_parts(url):
    if (not isinstance(url, str) or len(url) > 8192 or re.search(r'[\s\\\x00-\x1f\x7f]', url)):
        raise WebError("网址格式无效。")
    try:
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.hostname and not parts.username
                and "@" not in parts.netloc and "%" not in parts.netloc and parts.port != 0
                and parts.hostname.isascii() and not parts.hostname.endswith(".")):
            return parts
    except ValueError:
        pass
    raise WebError("仅允许无凭据的 HTTP(S) 网址，请使用规范域名。")


def origin(parts):
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def local_origin(url):
    parts = url_parts(url)
    if parts.port is None or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise WebError("开发站须指定协议、回环或私网 IP 和端口。")
    if parts.hostname != "localhost":
        try:
            addr = ipaddress.ip_address(parts.hostname)
        except ValueError:
            raise WebError("开发站仅支持 localhost 或明确的私网、回环 IP。") from None
        if not any(addr in network for network in LOCAL_RANGES):
            raise WebError("开发站地址不在允许的本地范围。")
    return origin(parts)


def public(address):
    ip = ipaddress.ip_address(address)
    if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified
            or ip.is_loopback or ip.is_link_local or "%" in address):
        return False
    if ip.version == 6:
        return not (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local
                    or ip in ipaddress.ip_network("64:ff9b::/96"))
    return True


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict
    data: bytes

    def text(self):
        charset = re.search(r'charset=["\']?([\w.-]+)', self.headers.get("content-type", ""), re.I)
        if charset:
            try:
                return self.data.decode(charset[1], "replace")
            except (LookupError, UnicodeError):
                pass
        return self.data.decode("utf-8", "replace")


class _Pinned:
    """Pass only already checked numeric addresses to the connector, preserving SNI and Host."""

    def __init__(self, host, addresses):
        self.host = host
        self.addresses = addresses

    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        if host != self.host:
            raise WebError("连接目标发生变化。")
        return [dict(hostname=host, host=ip, port=port, family=af, proto=socket.IPPROTO_TCP,
                     flags=socket.AI_NUMERICHOST) for af, ip in self.addresses]

    async def close(self):
        pass


class Network:
    def __init__(self, config, plugin):
        self.config = config
        self.plugin = plugin
        self.options = web_settings(config, plugin)
        self.requests = 0
        self.bytes = 0

    def limit(self, name, default, maximum, minimum=1):
        return number(self.options.get(name, default), minimum, maximum, name)

    def check(self):
        from .permissions import permits
        try:
            if (self.options.get("enabled") is True and permits(self.config, self.plugin.removeprefix("builtin."))
                    and same_config(self.options, web_settings(self.config, self.plugin))):
                return
        except (ValueError, OSError):
            pass
        raise WebError("联网授权已失效，请检查宿主配置。")

    def target(self, url):
        self.check()
        parts = url_parts(url)
        domains = self.options.get("domains", [])
        local = self.options.get("local_origins", [])
        if not all(isinstance(values, (list, tuple)) and all(isinstance(x, str) for x in values)
                   for values in (domains, local)):
            raise WebError("domains 和 local_origins 必须是字符串列表。")
        scheme, host, port = origin(parts)
        if (scheme, host, port) in {local_origin(item) for item in local}:
            return host, port, True
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise WebError("本地开发站未获授权。")
        if not any(item == "*" or host == item.lower() or
                   (item.startswith("*.") and host.endswith(item[1:].lower())) for item in domains):
            raise WebError("域名未获授权。")
        try:
            if not public(host):
                raise WebError("禁止访问非公网地址。")
        except ValueError:
            if "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
                raise WebError("域名无效。")
        return host, port, False

    async def resolve(self, url):
        host, port, local = self.target(url)
        if local:
            ip = "127.0.0.1" if host == "localhost" else host
            return _Pinned(host, [(socket.AF_INET6 if ":" in ip else socket.AF_INET, ip)])
        records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [(af, addr[0]) for af, _, _, _, addr in records]
        if not addresses or not all(public(ip) for _, ip in addresses):
            raise WebError("解析包含非公网地址，已拒绝。")
        return _Pinned(host, addresses)

    async def request(self, url, *, method="GET", headers=None, data=None, json=None):
        """Exactly one hop. No environment proxy, cookie store or implicit redirect."""
        import aiohttp
        from yarl import URL

        self.target(url)
        if self.requests >= self.limit("max_requests", 60, 500):
            raise WebError("本轮网络请求预算已用尽。")
        self.requests += 1
        cap = self.limit("max_bytes", 2_000_000, 10_000_000)
        total = self.limit("total_bytes", 16_000_000, 64_000_000)
        if self.bytes >= total:
            raise WebError("本轮网络字节预算已用尽。")
        try:
            async with asyncio.timeout(self.limit("timeout", 10, 60)):
                resolver = await self.resolve(url)
                target = URL(url)
                if (target.raw_host, target.port) != origin(url_parts(url))[1:]:
                    raise WebError("网址解析不一致。")
                self.check()
                connector = aiohttp.TCPConnector(resolver=resolver, use_dns_cache=False, force_close=True)
                async with aiohttp.ClientSession(connector=connector, trust_env=False, auto_decompress=False,
                                                  cookie_jar=aiohttp.DummyCookieJar()) as session:
                    async with session.request(method, target, allow_redirects=False, data=data, json=json,
                                               headers={**(headers or {}), "Accept-Encoding": "identity"}) as resp:
                        # HEAD and 304 may describe the GET representation without transferring it.
                        has_body = method != "HEAD" and resp.status not in (204, 304)
                        if has_body and resp.content_length and resp.content_length > min(cap, total - self.bytes):
                            raise WebError("响应超过字节预算。")
                        if has_body and resp.headers.get("Content-Encoding", "identity").lower() != "identity":
                            raise WebError("不支持压缩响应，请使用未压缩资源。")
                        body = bytearray()
                        async for chunk in resp.content.iter_chunked(65536):
                            self.bytes += len(chunk)
                            if len(body) + len(chunk) > cap or self.bytes > total:
                                raise WebError("响应超过字节预算。")
                            body.extend(chunk)
                        fields = {k.lower(): v for k, v in resp.headers.items()}
                        if "cache-control" in fields:
                            fields["cache-control"] = ", ".join(resp.headers.getall("Cache-Control"))
                        return Response(resp.status, fields, bytes(body))
        except TimeoutError:
            raise
        except aiohttp.ClientSSLError:
            raise WebError("TLS 证书或握手验证失败。") from None
        except (aiohttp.ClientError, OSError, ValueError):
            raise ConnectionError("网络连接失败。") from None
