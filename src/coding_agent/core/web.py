"""Shared web value types and validation, independent of host transport."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit


class WebError(Exception):
    """Only fixed, non-sensitive messages may be shown to the model."""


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


def configured_origin(url):
    parts = url_parts(url)
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise WebError("授权来源仅可包含协议、主机和端口。")
    return origin(parts)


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
