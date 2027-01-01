"""Synthetic security acceptance tests. No model credentials or external services."""

from base64 import b64encode, urlsafe_b64encode
import json
import shutil
from urllib.parse import quote, quote_plus

import pytest

from coding_agent.host.session.export import OutputFilter, mcp_arguments, redact
from coding_agent.host.tool_registry import build_default_registry


@pytest.mark.parametrize("path", [
    ".Env.Production", ".aws/credentials", ".GNUPG/private", ".netrc", ".npmrc", ".pypirc",
    "id_ed25519", "id_ecdsa", "tls.KEY", "cert.PFX", "sign.P12", ".coding-agent/auth.json",
    ".coding-agent/STOP-42", ".coding-agent/sessions/chat", ".coding-agent/packages/pkg/config",
    "x.security.json", "x.security.lock", ".agent-sessions/active",
])
async def test_sensitive_files_in_search_and_file_tools(tmp_path, path):
    root = tmp_path / "work"
    secret = root / "nested" / path
    secret.parent.mkdir(parents=True)
    secret.write_text("marker-private")
    (root / "visible").write_text("marker-public")
    tools = build_default_registry(str(root), discovery_tools=True)
    for tool, args in (("read", {}), ("edit", dict(old_string="marker", new_string="before")),
                       ("write", dict(content="modified")), ("grep", dict(pattern="marker"))):
        result = await tools.get(tool).execute(path="nested/" + path, **args)
        assert not result.ok and "marker-private" not in result.content
    assert secret.read_text() == "marker-private"
    if shutil.which("rg"):
        result = await tools.get("grep").execute(pattern="marker")
        assert result.ok and "marker-public" in result.content and "marker-private" not in result.content


@pytest.mark.skipif(not shutil.which("rg"), reason="requires rg")
async def test_search_excludes_linked_files(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "visible").write_text("marker-public")
    private = tmp_path / "private"
    private.write_text("marker-private")
    (root / "linked").hardlink_to(private)
    tools = build_default_registry(str(root), discovery_tools=True)
    for path in (".", "linked"):
        result = await tools.get("grep").execute(pattern="marker", path=path)
        assert "marker-private" not in result.content
        if path == ".":
            assert result.ok and "marker-public" in result.content


def test_encoded_credentials_at_every_byte_boundary():
    key = 'synthetic+ /?雪"'
    encodings = {key, quote(key, safe=""), quote_plus(key, safe=""),
                 json.dumps(key)[1:-1], json.dumps(key, ensure_ascii=False)[1:-1]}
    for encode in (b64encode, urlsafe_b64encode):
        encoded = encode(key.encode()).decode()
        encodings.update((encoded, encoded.rstrip("="), quote(encoded, safe="")))
    for value in encodings:
        assert redact({value: [value]}, (key,)) == {"[REDACTED]": ["[REDACTED]"]}
        raw = value.encode()
        for cut in range(len(raw) + 1):
            guard = OutputFilter((key,))
            assert guard.feed(raw[:cut]) + guard.feed(raw[cut:], final=True) == b"[REDACTED]"
    args = json.dumps({"nested": [{"api_key": "private", "Authorization": "private", "visible": 3}]})
    masked = json.loads(mcp_arguments(args, ()))
    assert "private" not in str(masked) and masked["nested"][0]["visible"] == 3
