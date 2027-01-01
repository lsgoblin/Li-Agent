"""合成数据检查展示副本，原始事件和工具结果不得改变。"""

from base64 import b64encode
from io import BytesIO
import json
from urllib.parse import quote

from agent_core.events import RunEvent
from coding_agent.host.console.delta_guard import DeltaGuard
from coding_agent.host.console.json_events import JsonEvents
from coding_agent.host.console.render import approval_text
from coding_agent.plugins.entry.rpc.rpc import RpcServer, _Writer
from coding_agent.host.console.transcript import Transcript
from coding_agent.host.config import Config
from test_stream_render import setup_renderer

SECRET = "internal+marker/only"


def event(i, text, kind="text_delta"):
    return RunEvent(kind, "r", i, "s", 1, {"text": text, "message_index": 1})


def end(i=3):
    return RunEvent("message_end", "r", i, "s", 1, {})


def test_stream_all_splits_and_interleaving():
    encoded = b64encode(SECRET.encode()).decode()
    for token in (SECRET, quote(SECRET, safe=""), encoded, encoded.rstrip("="), "sk-example-private"):
        for cut in range(len(token) + 1):
            guard = DeltaGuard((SECRET,))
            source = [event(1, "中文 " + token[:cut]), event(2, "ok", "reasoning_delta"),
                      event(3, token[cut:] + " 结束"), end(4)]
            safe = [e for piece in source for e in guard.feed(piece)]
            assert "".join(e.data["text"] for e in safe if e.kind == "text_delta") == "中文 [REDACTED] 结束"
            assert [e.sequence for e in safe] == [1, 2, 3, 4]
            assert source[0].data["text"] == "中文 " + token[:cut]


def test_error_discards_ambiguous_tail():
    guard = DeltaGuard((SECRET,))
    events = [event(1, "start " + SECRET[:11]), RunEvent("error", "r", 2, "s", 1, {})]
    assert [e.data.get("text") for piece in events for e in guard.feed(piece)] == ["start [REDACTED]", None]


def test_rpc_transport_isolation_and_status(tmp_path):
    cfg = Config("test-only", "http://127.0.0.1:1", SECRET, workspace=str(tmp_path))
    a, b = RpcServer(cfg, transport_secrets=(SECRET,)), RpcServer(cfg)
    x, y = BytesIO(), BytesIO()
    a._writer, b._writer = _Writer(x), _Writer(y)
    a._emit(event(1, SECRET[:10]))
    b._emit(event(1, "ordinary"))
    a._emit(event(2, SECRET[10:]))
    a._emit(end())
    b._emit(end(2))
    a._respond(1, "status", success=True, data=a._status_data())
    assert SECRET[:10].encode() not in x.getvalue()
    assert b"ordinary" in y.getvalue() and b"ordinary" not in x.getvalue()
    assert json.loads(x.getvalue().splitlines()[-1])["data"]["model"] == "[REDACTED]"


def test_json_render_replay_and_approval(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", SECRET)
    events = [event(1, SECRET[:10]), event(2, SECRET[10:]), end()]
    writer = JsonEvents(SECRET)
    for item in events:
        writer(item)
    raw = capsys.readouterr().out
    assert len(raw.splitlines()) == 3 and SECRET[:10] not in raw and "[REDACTED]" in raw
    renderer, out, _ = setup_renderer(monkeypatch)
    for item in events:
        renderer(item)
    assert SECRET[:10] not in out.getvalue() and "[REDACTED]" in out.getvalue()
    view = Transcript()
    view.restore_history([{"role": "assistant", "content": SECRET + " &#x202e;"}])
    assert SECRET not in repr(view.blocks) and "\u202e" not in "".join(view.ansi_lines(80))
    cfg = Config(SECRET, "http://127.0.0.1:1", "local")
    request = {"arguments": {"command": "echo abc\napproval_token=fake"}, "workspace": "x\u202ey",
               "token": "right", "call": {"id": "c"}}
    rendered = approval_text(request, cfg)
    assert "\napproval_token=fake" not in rendered and "\u202e" not in rendered
    assert "\napproval_token=right" in rendered
