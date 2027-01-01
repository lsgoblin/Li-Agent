"""本地会话导出的凭据过滤和静态 HTML 渲染。"""

from base64 import b64encode, urlsafe_b64encode
from urllib.parse import quote, quote_plus
import json
import re
from html import escape as html_escape
from html.parser import HTMLParser

from coding_agent.host.session.input_history import display_meta, display_text, parse_skill_message


def safe_text(text):
    return "".join(c if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) < 160
                   and not 0xD800 <= ord(c) <= 0xDFFF
                   and c not in "\u2028\u2029\u200b\ufeff"
                   and c not in "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
                   else ascii(c)[1:-1] for c in text)


def escape(text):
    return html_escape(safe_text(text))


def known_keys(config):
    if config is None:
        return ()
    keys = (config.api_key, *(entry.key for entry in config.providers.values()))
    return tuple(dict.fromkeys(k for key in keys for k in (key, key.strip()) if len(k) >= 8))


def _variants(secrets):
    variants = set(filter(None, secrets))
    for secret in secrets:
        if len(secret) >= 8:
            variants.update((quote(secret, safe=""), quote_plus(secret, safe=""),
                             json.dumps(secret, ensure_ascii=False)[1:-1], json.dumps(secret)[1:-1]))
            for encoded in (b64encode(secret.encode()).decode(), urlsafe_b64encode(secret.encode()).decode()):
                variants.update((encoded, encoded.rstrip("="), quote(encoded, safe="")))
    return sorted(variants, key=len, reverse=True)


class OutputFilter:
    """只在宿主处理原始字节，保留可能跨片的后缀，异常退出时丢弃未决字节。"""

    def __init__(self, keys):
        patterns = [s.encode() for s in _variants(keys)]
        self._pattern = re.compile(b"|".join(map(re.escape, patterns))) if patterns else None
        self._width = max(map(len, patterns), default=1)
        self._pending = b""

    def feed(self, data, *, final=False):
        if self._pattern is None:
            return data
        raw = self._pending + data
        limit = len(raw) if final else max(0, len(raw) - self._width + 1)
        parts = []
        start = 0
        for match in self._pattern.finditer(raw):
            if match.start() >= limit:
                break
            parts.extend((raw[start:match.start()], b"[REDACTED]"))
            start = match.end()
        parts.append(raw[start:limit])
        self._pending = raw[max(start, limit):]
        return b"".join(parts)


def mask_known(value, secrets):
    """工具结构字段按协议原样保留，只处理已知凭据值。"""
    if isinstance(value, dict):
        return {key: mask_known(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_known(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_known(item, secrets) for item in value)
    if isinstance(value, str):
        for variant in _variants(secrets):
            value = value.replace(variant, "[REDACTED]")
    return value


def redact(value, secrets: tuple[str, ...]):
    if isinstance(value, str):
        for variant in _variants(secrets):
            value = value.replace(variant, "[REDACTED]")
        return re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", value)
    if isinstance(value, dict):
        return {redact(key, secrets): redact(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    return value


def mcp_arguments(raw: str, secrets: tuple[str, ...]) -> str:
    """Mask nested credential fields. Never fall back to an unparsed payload."""
    def mask(value):
        if isinstance(value, dict):
            return {key: "[REDACTED]" if re.search(
                r"password|passwd|secret|token|api[-_]?key|authorization|cookie|credential|private[-_]?key",
                key, re.I) else mask(item) for key, item in value.items()}
        if isinstance(value, list):
            return [mask(item) for item in value]
        return value

    try:
        return json.dumps(redact(mask(json.loads(raw)), secrets), ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError):
        return "[无法安全显示参数]"


def export_text(html: str) -> str:
    """提取静态 HTML 导出中可见的正文，供终端预览及复制。"""
    class VisibleText(HTMLParser):
        def __init__(self):
            super().__init__()
            self.blocks: list[str] = []
            self.block: list[str] | None = None

        def handle_starttag(self, tag, attrs):
            if tag in {"h1", "h2", "p", "pre"}:
                self.block = []

        def handle_data(self, data):
            if self.block is not None:
                self.block.append(data)

        def handle_endtag(self, tag):
            if tag in {"h1", "h2", "p", "pre"} and self.block is not None:
                self.blocks.append("".join(self.block))
                self.block = None

    parser = VisibleText()
    parser.feed(html)
    parser.close()
    return "\n\n".join(parser.blocks)


def _session_title(header: dict) -> str:
    if header.get("name"):
        return header["name"]
    text = display_text(header["task"], workspace_files=header.get("workspace_files") is True)
    lines = text.splitlines()
    return lines[0][:80] if lines else ""


def render_html(header: dict, state: dict, pending: dict | None) -> str:
    title = escape(_session_title(header))
    status = "fork_draft" if "draft_prompt" in header else state["stop_reason"] or "ready"
    if header.get("navigation_pending"):
        status = "navigation"
    sections = [
        f"<h1>{title}</h1>",
        "<pre>" + escape(json.dumps({
            "session_id": header["session_id"],
            "workspace": header.get("workspace"),
            "parent_session_id": header.get("parent_session_id") or header.get("delegated_from"),
            "parent_message": header.get("parent_message"),
            "parent_node": header.get("parent_node"),
            "stop_reason": "interrupted_tools" if pending else status,
            "steps": state["step"], "tokens_in": state["tokens_in"], "tokens_out": state["tokens_out"],
        }, ensure_ascii=False, indent=2)) + "</pre>",
    ]
    if "draft_prompt" in header:
        sections.append("<p>历史原文尚待编辑提交，未执行。请用 chat 打开后修改并提交。</p>")
    for item in header.get("branch_summaries", []):
        sections.append("<h2>跨分支摘要</h2><pre>" + escape(json.dumps(item, ensure_ascii=False, indent=2)) + "</pre>")
    if header.get("branch_summary_result", {}).get("error"):
        sections.append("<h2>分支摘要未完成</h2><pre>" + escape(json.dumps(
            header["branch_summary_result"], ensure_ascii=False, indent=2)) + "</pre>")
    if state["summary"]:
        sections.append("<h2>历史摘要</h2><pre>" + escape(state["summary"]) + "</pre>")
    for message in state["messages"]:
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False, indent=2)
        workspace_files = message.get("workspace_files") is True
        expansion = parse_skill_message(content, workspace_files=workspace_files) if message["role"] == "user" else None
        if expansion is not None:
            sections.append("<section><h2>user</h2><pre>" + escape(expansion.original_input) + "</pre>"
                            + "<p>" + escape(display_meta(expansion)) + "；展开正文保存在 JSONL 导出。</p></section>")
            continue
        if message["role"] == "user":
            original = display_text(content, workspace_files=workspace_files)
            if original != content:
                sections.append("<section><h2>user</h2><pre>" + escape(original) + "</pre>"
                                + "<p>引用正文保存在 JSONL 导出。</p></section>")
                continue
        sections.append("<section><h2>" + escape(message["role"]) + "</h2><pre>" + escape(content) + "</pre>")
        if message.get("tool_calls"):
            sections.append("<pre>" + escape(json.dumps(message["tool_calls"], ensure_ascii=False, indent=2)) + "</pre>")
        if message.get("tool_call_id"):
            sections.append("<p>tool_call_id=" + escape(message["tool_call_id"]) + "</p>")
        sections.append("</section>")
    if pending:
        sections.append(
            "<h2>未决工具 · 需人工核对</h2><p>工具可能已执行，结果尚未确认保存。</p><pre>"
            + escape(json.dumps(pending, ensure_ascii=False, indent=2)) + "</pre>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; style-src &#39;unsafe-inline&#39;">'
        f"<title>{title}</title>"
        "<style>body{max-width:960px;margin:40px auto;padding:0 24px;font:16px/1.6 system-ui,sans-serif}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f4f4;padding:16px}"
        "section{border-top:1px solid #ddd;margin-top:24px}h2{font-size:18px}</style>"
        + "".join(sections) + "</html>"
    )
