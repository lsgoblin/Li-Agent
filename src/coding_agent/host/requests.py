"""Host-controlled model access for a checked view outside ordinary conversation turns."""

import asyncio
from contextlib import aclosing, asynccontextmanager

from agent_ai.native import stream_native
from agent_ai.openai_compatible import stream_chat
from agent_ai.responses import stream_responses
from coding_agent.core.security import Security
from coding_agent.harness.builder import AgentBuilder
from coding_agent.harness.services import context_provider, model_adapter
from coding_agent.plugin_runtime.providers import ModelTarget

from .config import Config
from .events import PluginEvents


def context_policy(config):
    return context_provider(config).policy(config)


def configured_stream(config: Config, services=None, *, transports=None):
    adapter = model_adapter(config, services=services)
    return adapter.bind(ModelTarget.from_config(config), transports or {
        "openai": stream_chat, "responses": stream_responses, "native": stream_native,
    })


@asynccontextmanager
async def model_turn(config, state, header, extensions, delegation):
    runtime = await AgentBuilder.build(config, extensions)
    delegated = bool(header.get("delegated_from"))
    async with runtime.turn(state.messages, delegation=delegation, delegated=delegated, discover_mcp=False) as caps:
        yield caps, PluginEvents(caps.extensions, caps.config, state, protected=caps.protected)


class PrivateRequestError(ValueError):
    """Safe user-facing rejection from the controlled request path."""


async def private_answer(bound, store, session_id, agent, header, sent, compose, verified):
    """Send a checked, tool-free view without attaching the dialogue history."""
    from agent_ai.types import StreamResponse
    from coding_agent.core.disk import run_disk
    from coding_agent.core.metrics import measured_stream

    request = compose(sent)

    async def checked(view, tools):
        # 额度预留与插件决策可能等待。紧邻模型适配器再次核对授权和实际输入。
        if await run_disk(verified) != sent or view != compose(sent) or tools:
            raise PrivateRequestError("发送内容已变化，请重新提问。")
        async with aclosing(configured_stream(bound, caps.services)(view, [])) as stream:
            async for event in stream:
                yield event

    async def unmetered():
        security = Security(store, session_id, bound)
        if security.enabled:
            raise PrivateRequestError("启用了会话预算或审计，请先打开会话。")
        async with security.guard("model", "main"), aclosing(checked(request, [])) as stream:
            async for event in stream:
                yield event

    reply = StreamResponse(summary=True)
    async with model_turn(bound, agent, header, None, False) as (caps, plugins):
        if not await plugins.allow("before_model_request", purpose="main"):
            raise PrivateRequestError("宿主或插件拒绝发送。")
        response = (measured_stream(checked, request, [], store=store, session_id=session_id,
                                    config=bound, purpose="main") if session_id else unmetered())
        size = 0
        async with asyncio.timeout(90), aclosing(response):
            async for event in response:
                size += len(event.text)
                if size > 65536 or not reply.accept(event):
                    raise PrivateRequestError("模型响应无效，已隐藏。")
        if reply.error():
            raise PrivateRequestError("模型未返回完整回答。")
        await plugins.emit("after_model_response", purpose="main")
    return "".join(reply.text)
