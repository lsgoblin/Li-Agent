"""MOD-05.1 图片文件输入：加载/校验、多模态请求、能力反馈与会话保存/恢复。"""

import base64
import json
import os
import struct
import subprocess
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime
from coding_agent.host.main import app
from coding_agent.host.console.render import render_diagnostics, render_state
from coding_agent.host.config import Config
from coding_agent.plugins.context.budget.policy import CompactPolicy
from coding_agent.plugins.context.summary.strategy import SummaryContext, summarize
from coding_agent.host.view import estimate_prompt_tokens, should_compact
from coding_agent.host.images import (
    IMAGE_TOKEN_ESTIMATE, ImageAttachment, ImageCapabilityError, image_token_estimate,
    load_image, load_images, require_image_support, sniff_mime, strip_image_payloads,
    to_wire_messages, validate_image_records,
)
from coding_agent.host.session.store import SessionStore

runner = CliRunner()

# 1x1 PNG（有效文件头与数据）
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    monkeypatch.setenv("AGENT_API_KEY", "synthetic-key")
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("AGENT_SESSION_DIR", str(tmp_path / "sessions"))
    return tmp_path


def _png(tmp_path: Path, name: str = "pixel.png") -> Path:
    path = tmp_path / name
    path.write_bytes(PNG_BYTES)
    return path


def png_with_padding(padding: int) -> bytes:
    """生成结构有效的 1x1 PNG，用 tEXt 块填充到约 padding 字节。"""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    text = b"pad\x00" + b"a" * max(0, padding - 4)
    idat = zlib.compress(b"\x00\x00\x00\x00\x00")
    return signature + chunk(b"IHDR", ihdr) + chunk(b"tEXt", text) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _large_png(tmp_path: Path, size: int = 21 * 1024, name: str = "large.png") -> Path:
    path = tmp_path / name
    path.write_bytes(png_with_padding(size))
    return path


def _capture_stream(calls):
    async def stream(messages, tools, **kwargs):
        calls.append(messages)
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")
    return stream


# --------------------------------- 单元 ---------------------------------- #
def test_sniff_mime_recognizes_and_rejects():
    assert sniff_mime(PNG_BYTES) == "image/png"
    assert sniff_mime(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert sniff_mime(b"GIF89a....") == "image/gif"
    assert sniff_mime(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff_mime(b"not an image") is None


def test_load_image_rejects_missing_empty_large_and_unknown(tmp_path):
    with pytest.raises(ValueError, match="不存在"):
        load_image(tmp_path / "missing.png")
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="为空"):
        load_image(empty)
    big = _png(tmp_path, "big.png")
    with pytest.raises(ValueError, match="过大"):
        load_image(big, max_bytes=10)
    bogus = tmp_path / "bogus.png"
    bogus.write_bytes(b"just text")
    with pytest.raises(ValueError, match="不支持的图片格式"):
        load_image(bogus)


def test_load_images_count_limit(tmp_path):
    with pytest.raises(ValueError, match="最多"):
        load_images([tmp_path / "a.png", tmp_path / "b.png"], max_count=1)


def test_image_record_roundtrip_and_wire(tmp_path):
    attachment = load_image(_png(tmp_path))
    record = attachment.to_record()
    validate_image_records([record])
    wire = to_wire_messages([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "看图", "images": [record]},
    ])
    assert wire[0] == {"role": "system", "content": "sys"}
    parts = wire[1]["content"]
    assert parts[0] == {"type": "text", "text": "看图"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    # 无图片的消息原样返回（同一对象）
    original = {"role": "assistant", "content": "hi"}
    assert to_wire_messages([original])[0] is original


def test_validate_image_records_rejects_bad_shape():
    good = load_image_from(PNG_BYTES)
    for bad in (None, [], [{}], [{**good, "mime": "image/tiff"}],
                [{**good, "size": 0}], [{**good, "sha256": "x"}]):
        with pytest.raises(ValueError):
            validate_image_records(bad)


def load_image_from(data: bytes) -> dict:
    import hashlib
    return {
        "name": "pixel.png", "mime": "image/png",
        "data": base64.b64encode(data).decode("ascii"),
        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
    }


def test_config_image_input_supported(monkeypatch, env):
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "test-model, other-vision")
    config = Config.from_env()
    assert config.image_models == ("test-model", "other-vision")
    assert config.image_input_supported is True
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "other-vision")
    assert Config.from_env().image_input_supported is False


def test_session_saves_and_restores_images(env):
    store = SessionStore(env / "sessions")
    record = load_image_from(PNG_BYTES)
    sid = store.new_session("看图", workspace=env, images=[record])
    state = store.load(sid)
    user = next(m for m in state.messages if m["role"] == "user")
    assert user["content"] == "看图"
    assert user["images"] == [record]


def test_session_rejects_images_on_non_user(env):
    store = SessionStore(env / "sessions")
    sid = store.new_session("t", workspace=env)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content": "x", "images": [load_image_from(PNG_BYTES)]})
    with pytest.raises(ValueError, match="只能位于用户消息"):
        store.append_step(sid, state)


# --------------------------------- CLI ----------------------------------- #
def test_run_image_unsupported_reports_and_creates_no_session(env, monkeypatch):
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "vision-only")
    called = []
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **k: pytest.fail("不应请求模型"))
    result = runner.invoke(app, ["run", "--json", "--image", str(_png(env)), "describe"])
    assert result.exit_code == 2
    assert "未确认支持图片输入" in result.stderr
    assert not list((env / "sessions").glob("*.jsonl")) if (env / "sessions").exists() else True
    assert not called


def test_run_image_supported_sends_multimodal_and_saves(env, monkeypatch):
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "test-model")
    calls = []
    monkeypatch.setattr(runtime.requests, "stream_chat", _capture_stream(calls))
    result = runner.invoke(app, ["run", "--json", "--image", str(_png(env)), "describe"])
    assert result.exit_code == 0, result.stderr
    # 请求里包含 image_url 数据 URL
    user_parts = [m for m in calls[0] if m["role"] == "user"][0]["content"]
    assert any(p.get("type") == "image_url" for p in user_parts)
    # 会话保存 sidecar
    events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    sid = events[0]["session_id"]
    state = SessionStore(env / "sessions").load(sid)
    user = next(m for m in state.messages if m["role"] == "user")
    assert user["images"][0]["mime"] == "image/png"


# ------------------------- 真实子进程 + 假模型 --------------------------- #
class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        self.server.requests.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1,
                 "model": "test-model",
                 "choices": [{"index": 0, "delta": {"content": "seen"}, "finish_reason": None}]}
        self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        done = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        self.wfile.write(("data: " + json.dumps(done) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


def test_real_process_image_loopback(env):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    home = env / "empty-home"
    home.mkdir(exist_ok=True)
    environ = dict(os.environ)
    environ.update({
        "PYTHONPATH": str(Path(runtime.__file__).resolve().parents[1]),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "AGENT_API_KEY": "synthetic-key", "AGENT_BASE_URL": base_url,
        "AGENT_MODEL": "test-model", "AGENT_IMAGE_MODELS": "test-model",
        "AGENT_SESSION_DIR": str(env / "sessions"),
        "HOME": str(home), "USERPROFILE": str(home),
    })
    try:
        proc = subprocess.run(
            [sys.executable, "-c", "from coding_agent.host.main import main; main()",
             "run", "--json", "--image", str(_png(env)), "describe"],
            cwd=str(env), env=environ, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    body = server.requests[-1].decode("utf-8")
    assert "image_url" in body and "data:image/png;base64," in body


# ----------------------- 预算、摘要与用量校准 --------------------------- #
def test_budget_estimate_separates_images_from_base64():
    small = load_image_from(PNG_BYTES)
    large = load_image_from(png_with_padding(21 * 1024))
    messages = [{"role": "user", "content": "describe", "images": [large]}]
    small_messages = [{"role": "user", "content": "describe", "images": [small]}]
    assert image_token_estimate(messages) == IMAGE_TOKEN_ESTIMATE
    small_est = estimate_prompt_tokens(small_messages)
    large_est = estimate_prompt_tokens(messages)
    # 图片按张数计费，不随 base64 字符数线性放大。
    assert large_est < 5_000
    assert abs(large_est - small_est) < 100
    stripped = strip_image_payloads(messages)
    assert "data" not in stripped[0]["images"][0]
    assert "data" in messages[0]["images"][0]


def test_default_budget_allows_normal_single_and_multi_images():
    record = load_image_from(png_with_padding(21 * 1024))
    one = [{"role": "user", "content": "describe", "images": [record]}]
    many = [{"role": "user", "content": "describe", "images": [record] * 10}]
    assert not should_compact(one, CompactPolicy(input_token_budget=32_000))
    assert not should_compact(many, CompactPolicy(input_token_budget=32_000))
    assert should_compact(many, CompactPolicy(input_token_budget=10_000))


async def test_summary_request_strips_image_base64():
    record = load_image_from(png_with_padding(21 * 1024))
    messages = [{"role": "user", "content": "describe", "images": [record]}]
    captured = []

    async def stream(request, tools):
        captured.append(request)
        yield StreamEvent("text_delta", text="摘要")
        yield StreamEvent("done", finish_reason="stop")

    result = await summarize(messages, CompactPolicy(input_token_budget=32_000), stream=stream)
    assert result.text == "摘要"
    payload = json.dumps(captured[0], ensure_ascii=False)
    assert record["data"] not in payload
    assert record["sha256"] in payload


def test_usage_sample_calibration_with_images():
    record = load_image_from(png_with_padding(21 * 1024))
    messages = [{"role": "user", "content": "describe", "images": [record]}]
    context = SummaryContext(CompactPolicy(input_token_budget=32_000), None, enabled=False)
    context.observe_request(messages, [], 9_000)
    assert context.main_policy.estimate(messages, []) == 9_000
    extended = [*messages, {"role": "assistant", "content": "ok"}]
    assert 9_000 < context.main_policy.estimate(extended, []) < 9_200


def test_require_image_support_only_blocks_saved_images():
    record = load_image_from(PNG_BYTES)
    require_image_support([{"role": "user", "content": "text"}], model="m", supported=False)
    require_image_support(
        [{"role": "user", "content": "img", "images": [record]}], model="m", supported=True)
    with pytest.raises(ImageCapabilityError, match="未确认支持图片"):
        require_image_support(
            [{"role": "user", "content": "img", "images": [record]}], model="m", supported=False)


# --------------------- 模型切换后的能力复查与保护 ----------------------- #
def _resumable_image_session(env):
    store = SessionStore(env / "sessions")
    sid = store.new_session("看图", workspace=env, images=[load_image_from(PNG_BYTES)])
    state = store.load(sid)
    state.step = 1
    state.stop_reason = "max_steps"
    state.messages.append({"role": "assistant", "content": "partial"})
    store.append_step(sid, state)
    return store, sid


def _finished_image_session(env):
    store = SessionStore(env / "sessions")
    sid = store.new_session("看图", workspace=env, images=[load_image_from(PNG_BYTES)])
    state = store.load(sid)
    state.step = 1
    state.finished = True
    state.stop_reason = "done"
    store.append_step(sid, state)
    return store, sid


async def test_resume_rejects_unsupported_image_model_without_request(env, monkeypatch):
    store, sid = _resumable_image_session(env)
    before = (env / "sessions" / f"{sid}.jsonl").read_bytes()
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(env), session_dir=str(env / "sessions"), image_models=())
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **k: pytest.fail("不应请求模型"))
    with pytest.raises(ImageCapabilityError, match="未确认支持图片"):
        await runtime.resume_task(sid, config, store=store)
    assert (env / "sessions" / f"{sid}.jsonl").read_bytes() == before
    assert store.load(sid).stop_reason == "max_steps"


async def test_resume_with_supported_image_model_continues(env, monkeypatch):
    store, sid = _resumable_image_session(env)
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(env), session_dir=str(env / "sessions"),
                    image_models=("test-model",))
    calls = []
    monkeypatch.setattr(runtime.requests, "stream_chat", _capture_stream(calls))
    state = await runtime.resume_task(sid, config, store=store)
    assert state.finished and state.stop_reason == "done"
    user = next(m for m in calls[0] if m["role"] == "user")
    assert any(part.get("type") == "image_url" for part in user["content"])


async def test_submit_turn_attaches_images_to_followup(env, monkeypatch):
    store = SessionStore(env / "sessions")
    sid = store.new_session("first", workspace=env)
    state = store.load(sid)
    state.step, state.finished, state.stop_reason = 1, True, "done"
    store.append_step(sid, state)
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(env), session_dir=str(env / "sessions"),
                    image_models=("test-model",))
    calls = []
    monkeypatch.setattr(runtime.requests, "stream_chat", _capture_stream(calls))
    await runtime.submit_turn(sid, "看这张", config, store=store,
                              images=[load_image(_png(env))])
    user = [m for m in store.load(sid).messages if m["role"] == "user"][-1]
    assert user["images"][0]["mime"] == "image/png"
    wire_user = calls[0][-1]
    assert wire_user["role"] == "user"
    assert any(part.get("type") == "image_url" for part in wire_user["content"])


async def test_submit_turn_rejects_unsupported_image_model_before_persisting(env, monkeypatch):
    store, sid = _finished_image_session(env)
    before = (env / "sessions" / f"{sid}.jsonl").read_bytes()
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(env), session_dir=str(env / "sessions"), image_models=())
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **k: pytest.fail("不应请求模型"))
    saved = []
    with pytest.raises(ImageCapabilityError, match="未确认支持图片"):
        await runtime.submit_turn(sid, "继续", config, store=store,
                                  on_user_saved=lambda: saved.append(1))
    assert saved == []
    assert (env / "sessions" / f"{sid}.jsonl").read_bytes() == before
    assert store.load(sid).stop_reason == "done"


def test_resume_command_reports_unsupported_image_model(env, monkeypatch):
    store, sid = _resumable_image_session(env)
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "")
    result = runner.invoke(app, ["resume", sid, "--json"])
    assert result.exit_code == 2
    assert "未确认支持图片" in result.stderr


def test_run_image_over_budget_reports_image_hint(env, monkeypatch):
    monkeypatch.setenv("AGENT_IMAGE_MODELS", "test-model")
    monkeypatch.setenv("AGENT_CONTEXT_TOKEN_BUDGET", "1000")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "100")
    monkeypatch.setenv("AGENT_CONTEXT_SAFETY_MARGIN", "100")
    monkeypatch.setattr(runtime.requests, "stream_chat", lambda *a, **k: pytest.fail("不应请求模型"))
    result = runner.invoke(app, ["run", "--image", str(_large_png(env)), "describe"])
    assert result.exit_code == 1
    assert "图片" in result.output and "AGENT_CONTEXT_TOKEN_BUDGET" in result.output


async def test_run_task_rejects_unsupported_images_before_session(env):
    config = Config(api_key="k", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(env), session_dir=str(env / "sessions"), image_models=())
    with pytest.raises(ImageCapabilityError, match="未确认支持图片"):
        await runtime.run_task("describe", config, images=[load_image(_png(env))])
    assert not list((env / "sessions").glob("*.jsonl")) if (env / "sessions").exists() else True


# --------------------------- 诊断与提示 -------------------------------- #
def test_diagnostics_and_render_show_image_budget_hint(env, capsys):
    store = SessionStore(env / "sessions")
    sid = store.new_session("看图", workspace=env, images=[load_image_from(PNG_BYTES)])
    state = store.load(sid)
    state.step = 1
    state.stop_reason = "context_overflow"
    store.append_step(sid, state)
    info = store.diagnostics(sid)
    assert info["image_count"] == 1
    render_diagnostics(info)
    out = capsys.readouterr().out
    assert "图片" in out and "AGENT_CONTEXT_TOKEN_BUDGET" in out
    render_state(store.load(sid))
    assert "图片" in capsys.readouterr().out


# --------------------- 真实子进程：默认预算普通/多图 -------------------- #
def _run_cli_loopback(env, image_args):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    home = env / "empty-home"
    home.mkdir(exist_ok=True)
    environ = dict(os.environ)
    environ.update({
        "PYTHONPATH": str(Path(runtime.__file__).resolve().parents[1]),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "AGENT_API_KEY": "synthetic-key", "AGENT_BASE_URL": base_url,
        "AGENT_MODEL": "test-model", "AGENT_IMAGE_MODELS": "test-model",
        "AGENT_SESSION_DIR": str(env / "sessions"),
        "AGENT_CONTEXT_TOKEN_BUDGET": "40000",
        "AGENT_MAX_OUTPUT_TOKENS": "4000",
        "AGENT_CONTEXT_SAFETY_MARGIN": "4000",
        "HOME": str(home), "USERPROFILE": str(home),
    })
    try:
        proc = subprocess.run(
            [sys.executable, "-c", "from coding_agent.host.main import main; main()",
             "run", "--json", *image_args, "describe"],
            cwd=str(env), env=environ, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
    finally:
        server.shutdown()
    return proc, server.requests


def test_real_process_default_budget_delivers_large_and_multi_images(env):
    first = _large_png(env, 21 * 1024, "one.png")
    second = _large_png(env, 21 * 1024, "two.png")
    proc, requests = _run_cli_loopback(
        env, ["--image", str(first), "--image", str(second)])
    assert proc.returncode == 0, proc.stderr
    body = requests[-1].decode("utf-8")
    assert body.count('"type":"image_url"') == 2
    assert "data:image/png;base64," in body
