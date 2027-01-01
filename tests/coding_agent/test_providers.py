"""No network, no user settings, only synthetic conversations."""
import asyncio
import json
from dataclasses import replace

import httpx2 as httpx
import pytest

from agent_ai.native import ProviderError, stream_native
from coding_agent.host.runtime import run_task, session_config, submit_turn, switch_model
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in ("AGENT_API_KEY", "AGENT_MODEL", "AGENT_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    providers = {}
    for name in ("anthropic", "gemini", "openai"):
        monkeypatch.setenv(name.upper(), "synthetic-" + name)
        providers[name] = dict(protocol=name, baseUrl=f"https://{name}.invalid/v1",
                               apiKeyEnv=name.upper(), models={"same": {"imageInput": name == "anthropic"}})
    path = tmp_path / ".coding-agent/settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps(dict(model="@anthropic/same", providers=providers)))
    (tmp_path / "sample").write_text("fixture-text")
    return path


def test_credentials(setup, monkeypatch):
    config = Config.from_env()
    assert config.image_input_supported and config.wire_model == "same"
    assert "synthetic" not in repr(config)
    assert "synthetic-gemini" in Config.export_secrets_from_env()
    other = replace(config, model="@gemini/same")
    assert other.api_key == "synthetic-gemini" and not other.image_input_supported
    monkeypatch.setenv("AGENT_API_KEY", "legacy-key")
    monkeypatch.setenv("AGENT_BASE_URL", "https://legacy.invalid")
    monkeypatch.setenv("AGENT_MODEL", "same")
    legacy = Config.from_env()
    assert legacy.model == "same" and legacy.api_key == "legacy-key"
    assert replace(legacy, model="@gemini/same").api_key == other.api_key
    for value in ("", "legacy-key", "synthetic-openai"):
        monkeypatch.setenv("GEMINI", value)
        active = Config.from_env()
        assert active.model == "same" and active.api_key == "legacy-key"
        with pytest.raises(ValueError, match="独立凭据") as exc:
            replace(active, model="@gemini/same")
        assert "synthetic" not in str(exc.value)


def frames(name, call):
    if name == "anthropic":
        yield dict(type="message_start", message=dict(usage=dict(input_tokens=7, cache_read_input_tokens=2)))
        block = dict(type="tool_use", id="t1", name="read", input={}) if call else dict(type="text", text="")
        yield dict(type="content_block_start", index=0, content_block=block)
        if call:
            for fragment in ('{"path":', '"sample"}'):
                yield dict(type="content_block_delta", index=0, delta=dict(type="input_json_delta", partial_json=fragment))
        else:
            yield dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text="ok"))
        yield dict(type="content_block_stop", index=0)
        yield dict(type="message_delta", delta=dict(stop_reason="tool_use" if call else "end_turn"),
                   usage=dict(output_tokens=4))
        yield dict(type="message_stop")
    else:
        part = (dict(functionCall=dict(id="t2", name="read", args={"path": "sample"}), thoughtSignature="sig")
                if call else dict(text="ok"))
        yield dict(candidates=[dict(content=dict(parts=[part]))])
        yield dict(candidates=[dict(finishReason="STOP")],
                   usageMetadata=dict(promptTokenCount=9, candidatesTokenCount=3, thoughtsTokenCount=1))


def sse(items):
    return "".join("data: " + json.dumps(x) + "\n\n" for x in items)


async def test_switch_and_resume(setup, monkeypatch):
    seen = []
    async def send(self, req):
        name = req.url.host.split(".")[0]
        body = json.loads(req.content)
        seen.append((name, body))
        assert [v for v in req.headers.values() if "synthetic-" in v] == [
            ("Bearer " if name == "openai" else "") + "synthetic-" + name]
        if name == "openai":
            assert body["model"] == "same" and "thoughtSignature" not in str(body) and "'signature'" not in str(body)
            delta = dict(index=0, delta=dict(content="ok"), finish_reason="stop")
            return httpx.Response(200, text=sse([dict(choices=[delta])]) + "data: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        if name == "anthropic":
            assert req.headers["anthropic-version"] and req.headers["x-api-key"]
            assert req.url.path == "/v1/messages" and body["system"] and body["tools"][0]["input_schema"]
        else:
            assert req.headers["x-goog-api-key"] and req.url.query == b"alt=sse"
            assert req.url.path.endswith("/models/same:streamGenerateContent") and body["systemInstruction"]
        return httpx.Response(200, text=sse(frames(name, sum(n == name for n,b in seen) == 1)))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    config = Config.from_env()
    store = SessionStore(config.session_dir)
    first = await run_task("read sample", config, store=store)
    sid = first.session_id
    assert first.finished and first.tokens_in == 18 and first.tokens_out == 8, (first.stop_reason, len(seen))
    result = seen[1][1]["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "t1" and "fixture-text" in result["content"]
    with pytest.raises(ValueError, match="confirm-history"):
        await switch_model(sid, "@gemini/same", config, store=store)
    assert store.selected_model(sid) == config.model and len(seen) == 2
    with store.claim(sid), pytest.raises(RuntimeError):
        await switch_model(sid, "@gemini/same", config, store=store, confirm_history=True)
    await switch_model(sid, "@gemini/same", config, store=store, confirm_history=True)
    store = SessionStore(config.session_dir)
    second = await submit_turn(sid, "read again", Config.from_env(), store=store)
    assert second.finished and second.tokens_in == 36 and second.tokens_out == 16
    rows = seen[3][1]["contents"]
    assert rows[-2]["parts"][0]["thoughtSignature"] == "sig"
    assert rows[-1]["parts"][0]["functionResponse"]["id"] == "t2"
    setup.write_text(setup.read_text().replace("gemini.invalid", "changed.invalid"))
    with pytest.raises(ValueError, match="端点"):
        session_config(Config.from_env(), store, sid)
    await switch_model(sid, "@openai/same", config, store=store, confirm_history=True)
    third = await submit_turn(sid, "finish", config, store=store)
    assert third.finished and len(seen) == 5
    assert "synthetic-" not in store._path(sid).read_text()


@pytest.mark.parametrize("protocol", ["anthropic", "gemini"])
async def test_failures_and_cancel(protocol):
    def stream(send):
        return stream_native([dict(role="user", content="hello")], [], protocol=protocol, api_key="fake",
                             base_url="https://test.invalid", model="m", max_tokens=30, scope="s",
                             transport=httpx.MockTransport(send))
    for status in (302, 401, 429, 500):
        with pytest.raises(ProviderError) as exc:
            await anext(stream(lambda r: httpx.Response(status, text="secret")))
        assert exc.value.status_code == status and "secret" not in str(exc.value)
    partial = list(frames(protocol, True))[:-1]
    with pytest.raises(ProviderError):
        await anext(stream(lambda r: httpx.Response(200, text=sse(partial))))
    blocked = ([dict(type="message_delta", delta=dict(stop_reason="refusal")), dict(type="message_stop")]
               if protocol == "anthropic" else [dict(promptFeedback=dict(blockReason="SAFETY"))])
    events = [e async for e in stream(lambda r: httpx.Response(200, text=sse(blocked)))]
    assert events[-1].finish_reason == "content_filter"
    closed = asyncio.Event()
    class Pending(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse(partial).encode()
            await asyncio.Event().wait()
        async def aclose(self):
            closed.set()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(stream(lambda r: httpx.Response(200, stream=Pending()))), .1)
    assert closed.is_set()


async def test_chat_confirmation_and_image_guard(setup, monkeypatch, capsys):
    from coding_agent.plugins.entry import terminal as cli
    from coding_agent.host.images import load_image, ImageCapabilityError

    async def offline(self, request):
        assert request.method == "GET" and request.url.path == "/v1/models"
        return httpx.Response(404)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    config = Config.from_env()
    store = SessionStore(config.session_dir)
    sid = store.new_session("synthetic", workspace=config.workspace, initial_model=config.model,
                            endpoint_id=config.endpoint_id)
    state = store.load(sid)
    state.stop_reason = "model_error:ProviderError"
    store.append_step(sid, state)
    commands = iter(["/model", "/model @gemini/same", "/model", "/model @gemini/same --confirm-history", "/exit"])

    class Prompt:
        async def prompt_async(self):
            return next(commands)

    monkeypatch.setattr(cli, "new_prompt", Prompt)
    await cli.chat(config, session_id=sid)
    output = capsys.readouterr().out
    assert "confirm-history" in output and output.count("当前模型：@anthropic/same") == 2
    assert "synthetic-" not in output and store.selected_model(sid) == "@gemini/same"
    image = setup.parent / "img.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
    sid = store.new_session("with image", workspace=config.workspace, initial_model=config.model,
                            images=[load_image(image).to_record()], endpoint_id=config.endpoint_id)
    with pytest.raises(ImageCapabilityError):
        await switch_model(sid, "@gemini/same", config, store=store, confirm_history=True)
    assert store.selected_model(sid) == config.model


async def test_unbound_and_incompatible_history(setup):
    config = Config.from_env()
    store = SessionStore(config.session_dir)
    sid = store.new_session("old", workspace=config.workspace)
    with pytest.raises(ValueError, match="确认"):
        session_config(config, store, sid)
    await switch_model(sid, config.model, config, store=store, confirm_history=True)
    state = store.load(sid)
    state.messages.extend([
        dict(role="assistant", content=None, tool_calls=[dict(id="bad", type="function",
             function=dict(name="read", arguments="oops"))]),
        dict(role="tool", tool_call_id="bad", content="failed"),
    ])
    store.append_step(sid, state)
    with pytest.raises(ValueError, match="历史工具"):
        await switch_model(sid, "@gemini/same", config, store=store, confirm_history=True)
    assert store.selected_model(sid) == config.model


@pytest.mark.parametrize("protocol", ["anthropic", "gemini"])
async def test_length_and_stream_error_discard_pending_calls(protocol):
    async def decode(extra):
        def send(req):
            items = list(frames(protocol, True))[:(-2 if protocol == "anthropic" else -1)]
            return httpx.Response(200, text=sse(items + extra))
        return [e async for e in stream_native([], [], protocol=protocol, api_key="fake",
                base_url="https://test.invalid", model="m", max_tokens=30, scope="s",
                transport=httpx.MockTransport(send))]
    end = ([dict(type="message_delta", delta=dict(stop_reason="max_tokens")), dict(type="message_stop")]
           if protocol == "anthropic" else [dict(candidates=[dict(finishReason="MAX_TOKENS")])])
    events = await decode(end)
    assert all(e.kind != "tool_call" for e in events) and events[-1].finish_reason == "length"
    with pytest.raises(ProviderError) as exc:
        await decode([{"error": {"type": "rate_limit_error", "message": "private"}}])
    assert exc.value.status_code == 429 and "private" not in str(exc.value)
