"""Offline protocol and chat checks, no provider credentials or live requests."""

import json
from dataclasses import replace

import httpx2 as httpx
import pytest

from agent_ai.catalog import _allowed_efforts, list_models
from agent_ai.native import ProviderError
from agent_ai.responses import response_input, stream_responses
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat
from coding_agent.plugins.entry.model_catalog import ChatModels
from coding_agent.host.config import Config
from coding_agent.host.session.store import SessionStore
from coding_agent.host.convergence import delivery_hint
from tests.coding_agent.test_chat import script_input
from tests.coding_agent.test_providers import sse


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("AGENT_MODEL", "AGENT_API_KEY", "AGENT_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LOCAL_TEST_GATEWAY", "synthetic-token")
    path = tmp_path / ".coding-agent/settings.json"
    path.parent.mkdir()
    provider = dict(protocol="responses", apiKeyEnv="LOCAL_TEST_GATEWAY", baseUrl="https://gateway.invalid/v1",
                    models={"base": {"imageInput": True, "reasoningEfforts": ["low", "high"]}})
    path.write_text(json.dumps(dict(model="@demo/base", providers={"demo": provider})))
    return Config.from_env()


def complete(output):
    return {"type": "response.completed", "response": {
        "status": "completed", "output": output,
        "usage": {"input_tokens": 17, "output_tokens": 3, "input_tokens_details": {"cached_tokens": 5}}}}


async def test_chat_discovery_and_effort(config, monkeypatch, capsys):
    methods, requests = [], []

    async def send(self, req):
        methods.append(req.method)
        assert req.headers["authorization"] == "Bearer synthetic-token"
        if req.method == "GET":
            assert req.url.path == "/v1/models" and not req.content
            name = "first" if len(methods) == 1 else "second"
            return httpx.Response(200, json={"data": [{"id": name, "reasoning_efforts": ["low", "high"]}]})
        assert req.url.path == "/v1/responses"
        requests.append(json.loads(req.content))
        return httpx.Response(200, text=sse([{"type": "response.output_text.delta", "delta": "ok"},
                                             complete([])]))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    script_input(monkeypatch, "/model first-invalid", "/model @demo/first", "/effort high", "/model",
                 "/model refresh", "/model @demo/second", "/effort", "/effort low", "/effort medium",
                 "/model", "hello", "/effort default", "again", "/model @demo/first", "/effort", "/exit")
    await chat.chat(config)
    output = capsys.readouterr().out
    assert methods == ["GET", "GET", "POST", "POST"], output
    assert "当前模型：@demo/first" in output and "当前模型：@demo/second" in output
    assert "原设置未变" in output and "可用档位：low、high" in output
    assert output.count("@demo/first · 推理级别：high") >= 2
    assert "synthetic-token" not in output
    assert requests[0]["model"] == "second" and requests[0]["reasoning"] == {"effort": "low"}
    assert "reasoning" not in requests[1] and "reasoning_effort" not in requests[1]
    assert config.model_catalog == ("@demo/base",)


async def test_responses_real_tool_and_write_check(config, monkeypatch, tmp_path):
    seen = []
    args = json.dumps({"path": "result.txt", "content": "verified"})
    call = dict(type="function_call", id="fc_1", call_id="call_1", name="write", arguments=args)

    async def send(self, req):
        assert req.url.path == "/v1/responses"
        seen.append(json.loads(req.content))
        if len(seen) == 1:
            frames = [dict(type="response.output_item.added", item={**call, "arguments": ""}, output_index=0),
                      dict(type="response.function_call_arguments.delta", delta=args, output_index=0),
                      dict(type="response.output_item.done", item=call, output_index=0),
                      complete([dict(type="reasoning", encrypted_content="opaque"), call])]
        else:
            frames = [dict(type="response.output_text.delta", delta="ok"),
                      complete([dict(type="message", content=[dict(type="output_text", text="ok")])])]
        return httpx.Response(200, text=sse(frames))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    config = replace(config, max_output_tokens=512)
    store = SessionStore(config.session_dir)
    state = await app.run_task("write file", config, store=store)
    assert state.finished and state.messages[-1]["content"] == "ok", state.stop_reason
    assert (tmp_path / "result.txt").read_text() == "verified"
    assert (state.tokens_in, state.tokens_out) == (34, 6)
    assert seen[0]["store"] is False and seen[0]["max_output_tokens"] == 512
    assert "messages" not in seen[0] and seen[0]["input"][-1]["role"] == "user"
    assert any(t["name"] == "write" and t["strict"] is False for t in seen[0]["tools"])
    sent = seen[1]["input"]
    assert sent[-3] == dict(type="reasoning", encrypted_content="opaque", summary=[])
    assert "opaque" not in str(response_input(state.messages, "different-endpoint"))
    assert sent[-2]["type"] == "function_call" and sent[-1]["type"] == "function_call_output"
    assert sent[-1]["call_id"] == sent[-2]["call_id"] == "call_1"
    assert "逐项检查最终文件" in sent[-1]["output"]
    assert "逐项检查最终文件" not in str(store.load(state.session_id).messages)
    old = config.providers["demo"]
    changed = replace(config, providers={"demo": replace(old, protocol="openai")})
    with pytest.raises(ValueError, match="协议"):
        app.session_config(changed, store, state.session_id)
    with pytest.raises(ValueError, match="confirm-history"):
        await app.switch_model(state.session_id, config.model, changed, store=store)
    await app.switch_model(state.session_id, config.model, changed, store=store, confirm_history=True)

    async def chat_send(self, req):
        assert req.url.path == "/v1/chat/completions"
        assert b"opaque" not in req.content and b'"responses"' not in req.content
        delta = dict(index=0, delta=dict(content="ok"), finish_reason="stop")
        return httpx.Response(200, text=sse([dict(choices=[delta])]) + "data: [DONE]\n\n",
                              headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", chat_send)
    follow = await app.submit_turn(state.session_id, "continue", changed, store=store)
    assert follow.finished, follow.stop_reason


@pytest.mark.parametrize("termination", ["eof", "failed", "length", "duplicate", "bad_args", "redirect", "conflict"])
async def test_no_calls_on_unconfirmed_output(termination):
    call = dict(type="function_call", call_id="abc", name="write", arguments="{}")
    frames = [dict(type="response.output_item.done", item=call)]
    if termination == "failed":
        frames.append(dict(type="response.failed", response={"error": "private"}))
    if termination == "length":
        frames.append(dict(type="response.incomplete", response={"incomplete_details": {"reason": "max_output_tokens"}}))
    if termination == "duplicate":
        frames.append(complete([call, call]))
    if termination == "conflict":
        frames.append(complete([]))
    if termination == "bad_args":
        frames.append(complete([{**call, "arguments": "["}]))

    def send(req):
        assert req.url.host == "local.invalid"
        if termination == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.invalid"})
        return httpx.Response(200, text=sse(frames))

    events = []
    try:
        async for event in stream_responses([], [], api_key="fake", base_url="https://local.invalid/v1",
                                            model="model", transport=httpx.MockTransport(send)):
            events.append(event)
    except ProviderError as exc:
        assert termination != "length" and "private" not in str(exc)
    else:
        assert termination == "length" and events[-1].finish_reason == "length"
    assert not any(e.kind == "tool_call" for e in events)


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
async def test_catalog_headers_and_paging(protocol):
    paths = []

    def send(req):
        paths.append(req.url.path)
        assert req.url.path == "/v1/models"
        if protocol == "gemini":
            assert req.headers["x-goog-api-key"] == "fake"
            return httpx.Response(200, json={"models": [{"name": "models/new"}]})
        if protocol == "anthropic":
            assert req.headers["x-api-key"] == "fake"
            if len(paths) == 1:
                return httpx.Response(200, json={"data": [], "has_more": True, "last_id": "previous"})
            assert req.url.params["after_id"] == "previous"
        else:
            assert req.headers["authorization"] == "Bearer fake"
        return httpx.Response(200, json={"data": [{"id": "new"}, {"id": "bad\nname"}, {"id": "fake"}]})
    assert await list_models(protocol, "https://test.invalid/v1", "fake",
                             transport=httpx.MockTransport(send)) == {"new": None}


async def test_refresh_failure_preserves_profiles_and_unknown_effort(config, monkeypatch):
    directory = ChatModels()
    responses = iter([httpx.Response(200, json={"data": [{"id": "base"}, {"id": "added"}]}),
                      httpx.Response(403, text="private")])

    async def send(self, req):
        return next(responses)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    await directory.refresh(config)
    notice = await directory.refresh(config)
    assert "失败" in notice and "private" not in notice
    updated = directory.apply(config)
    assert updated.image_input_supported
    with pytest.raises(ValueError):
        directory.effort(updated, ["medium"])
    other = replace(updated, model="@demo/added")
    assert "未知" in directory.effort(other, [])
    directory.effort(other, ["medium"])
    assert directory.apply(other).reasoning_effort == "medium"
    assert directory.apply(updated).reasoning_effort is None
    assert "added" not in str(config.providers)


async def test_legacy_chat_protocol_and_default(config, monkeypatch, tmp_path):
    requests = []

    async def send(self, req):
        if req.method == "GET":
            assert req.url.path == "/v1/models"
            return httpx.Response(200, json={"data": [{"id": "new-model"}]})
        assert req.url.path == "/v1/chat/completions"
        requests.append(json.loads(req.content))
        delta = dict(index=0, delta=dict(content="ok"), finish_reason="stop")
        return httpx.Response(200, text=sse([dict(choices=[delta])]) + "data: [DONE]\n\n",
                              headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    legacy = Config(api_key="fake", base_url="https://legacy.invalid/v1", model="first",
                    workspace=str(tmp_path), session_dir=config.session_dir)
    script_input(monkeypatch, "/model new-model", "/effort high", "first", "/effort default", "next", "/exit")
    await chat.chat(legacy)
    assert len(requests) == 2
    assert requests[0]["model"] == "new-model" and requests[0]["reasoning_effort"] == "high"
    assert "messages" in requests[0] and "input" not in requests[0] and "reasoning_effort" not in requests[1]


def test_image_and_no_foreign_reasoning():
    item = {"type": "image_url", "image_url": {"url": "data:image/png;base64,123"}}
    rows = response_input([dict(role="user", content=[item]), dict(role="assistant", content="text",
                                                                   reasoning_content="private")])
    assert rows[0]["content"][0]["type"] == "input_image"
    assert "private" not in str(rows)


@pytest.mark.parametrize("payload,expected", [
    ({"error": {"param": "reasoning.effort", "message": "Supported values are: 'low', 'high', and 'xhigh'."}},
     ("low", "high", "xhigh")),
    ({"detail": [{"loc": ["body", "reasoning_effort"], "msg": "Input should be 'low' or 'max'"}]},
     ("low", "max")),
    ({"error": {"message": "reasoning_effort: invalid value, expected one of low, high"}}, ("low", "high")),
    ({"error": {"param": "model", "message": "Allowed values: low, high"}}, None),
    ({"error": {"message": "reasoning_effort high is not supported"}}, None),
    ({"error": "reasoning_effort invalid values: low, high"}, None),
    ({"error": {"message": "Unsupported value: li_agent_probe. Supported values are: 'low' and 'high'."}},
     ("low", "high")),
    ({"error": {"message": "reasoning_effort must be one of the supported levels, not high"}}, None),
    ({"error": {"message": "invalid reasoning_effort", "allowed_values": ["low", "custom"]}}, ("low",)),
])
def test_explicit_effort_values_only(payload, expected):
    assert _allowed_efforts(payload) == expected


@pytest.mark.parametrize("protocol", ["openai", "responses"])
async def test_chat_refresh_effort(config, monkeypatch, capsys, protocol):
    config = replace(config, providers={"demo": replace(config.providers["demo"], protocol=protocol)})
    calls = []

    async def send(self, req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "dynamic"}]})
        body = json.loads(req.content)
        calls.append(body)
        assert body["model"] == "dynamic" and "tools" not in body
        if protocol == "openai":
            assert req.url.path == "/v1/chat/completions"
            assert body["messages"] == [{"role": "user", "content": "."}]
            assert body["reasoning_effort"] == "li_agent_probe" and body["max_tokens"] == 1
        else:
            assert req.url.path == "/v1/responses"
            assert body["input"] == "." and body["store"] is False
            assert body["reasoning"]["effort"] == "li_agent_probe" and body["max_output_tokens"] == 16
        if len(calls) == 2:
            return httpx.Response(403, text="private error content")
        return httpx.Response(400, json={"error": {"param": "reasoning_effort",
                                                  "message": "Supported values: low, max. private error content"}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    script_input(monkeypatch, "/model @demo/dynamic", "/effort high", "/effort refresh", "/effort",
                 "/effort low", "/effort refresh", "/effort medium", "/model refresh",
                 "/model @demo/base", "/effort", "/model @demo/dynamic", "/effort", "/exit")
    await chat.chat(config)
    output = capsys.readouterr().out
    assert len(calls) == 2, output
    assert "已刷新" in output and "不在可用列表" in output
    assert "HTTP 403" in output and "private error content" not in output
    assert "不支持该推理档位" in output and "可用档位：low、high" in output
    assert output.count("推理级别：low · 可用档位：low、max") >= 2
    assert not SessionStore(config.session_dir).list_sessions()


async def test_effort_budget_and_history(config, monkeypatch):
    config = replace(config, max_model_requests=1)
    store = SessionStore(config.session_dir)
    sid = store.new_session("private prompt", workspace=config.workspace, initial_model=config.model,
                            endpoint_id=config.endpoint_id)
    calls = []

    async def send(self, req):
        calls.append(req)
        assert b"private prompt" not in req.content
        return httpx.Response(422, json={"error": {"param": "reasoning.effort", "allowed_values": ["high"]}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    before = store.load(sid)
    assert await app.refresh_efforts(config, store, sid, None) == ("high",)
    with pytest.raises(PermissionError, match="耗尽"):
        await app.refresh_efforts(config, store, sid, None)
    assert len(calls) == 1 and store.load(sid) == before


async def test_effort_denied_before_dispatch(config, monkeypatch):
    async def forbidden(*args):
        pytest.fail("probe must not be sent")

    monkeypatch.setattr(app, "probe_efforts", forbidden)
    store = SessionStore(config.session_dir)
    with pytest.raises(ValueError, match="预算"):
        await app.refresh_efforts(replace(config, max_model_requests=1), store, None, None)
    with pytest.raises(ValueError, match="协议"):
        native = replace(config, providers={"demo": replace(config.providers["demo"], protocol="gemini")})
        await app.refresh_efforts(native, store, None, None)
    monkeypatch.setattr(Config, "execution_stopped", lambda self: True)
    with pytest.raises(PermissionError):
        await app.refresh_efforts(config, store, None, None)


@pytest.mark.parametrize("status", [200, 302, 401, 429, 500, 400])
async def test_effort_no_retry_or_error_body(config, monkeypatch, status):
    seen = []

    async def send(self, req):
        seen.append(req)
        return httpx.Response(status, headers={"Location": "https://other.invalid"}, text="private error")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    with pytest.raises(ValueError) as caught:
        await app.refresh_efforts(config, SessionStore(config.session_dir), None, None)
    assert len(seen) == 1 and "private" not in str(caught.value)


def test_check_only_after_successful_write():
    call = {"id": "a", "function": {"name": "read"}}
    result = dict(role="tool", tool_call_id="a", content="已创建 a")
    messages = [dict(role="assistant", tool_calls=[call]), result]
    assert delivery_hint(1, None, messages) is None
    call["function"]["name"] = "edit"
    result["content"] = "已修改：a"
    assert "逐项检查" in delivery_hint(1, None, messages)
    assert delivery_hint(1, None, messages, include_tool_hints=False) is None
    result["content"] = "工具执行失败：无权限"
    assert delivery_hint(1, None, messages) is None


async def test_same_id_different_providers(config, monkeypatch):
    first = config.providers["demo"]
    second = replace(first, key="second-token", url="https://second.invalid/v1")
    config = replace(config, providers={"demo": first, "other": second})

    async def send(self, req):
        other = req.url.host == "second.invalid"
        assert req.headers["authorization"] == ("Bearer second-token" if other else "Bearer synthetic-token")
        return httpx.Response(200, json={"data": [{"id": "same", "reasoning_efforts": ["high" if other else "low"]}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    models = ChatModels()
    await models.refresh(config)
    config = models.apply(config)
    one = replace(config, model="@demo/same")
    two = replace(config, model="@other/same")
    models.effort(one, ["low"])
    with pytest.raises(ValueError):
        models.effort(two, ["low"])
    assert models.apply(two).reasoning_effort is None
    assert models.apply(one).reasoning_effort == "low"


async def test_invalid_url_and_disabled_provider_do_not_fetch(monkeypatch, config):
    async def forbidden(*args):
        pytest.fail("catalog request should not be sent")

    monkeypatch.setattr("coding_agent.plugins.entry.model_catalog.list_models", forbidden)
    models = ChatModels()
    legacy = Config(api_key="fake", base_url="http://insecure.invalid/v1", model="primary")
    assert "没有可刷新" in await models.refresh(legacy)
    disabled = replace(config.providers["demo"], key="", unavailable="disabled")
    mixed = replace(config, providers={"demo": config.providers["demo"], "other": disabled})
    called = []

    async def fetch(protocol, url, key):
        called.append(url)
        return {}

    monkeypatch.setattr("coding_agent.plugins.entry.model_catalog.list_models", fetch)
    await models.refresh(mixed)
    assert called == [config.base_url]
