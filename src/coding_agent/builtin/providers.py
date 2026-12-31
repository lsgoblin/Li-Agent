"""Trusted implementation factories. No discovery, activation or project imports here."""

from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
import os
from pathlib import Path
from collections.abc import Callable

from agent_ai.native import history
from agent_ai.responses import response_input
from agent_ai.tokenization import FLASH, FlashCounter
from agent_core.tools import ToolRegistry

from ..core.context import CompactPolicy, SummaryContext, request_view, should_compact
from ..core.memory_session import MemorySessionStore
from ..core.session import SessionStore
from ..profile import Service


@dataclass(frozen=True, slots=True)
class ModelTarget:
    """Only the selected endpoint is available to an adapter."""

    protocol: str
    api_key: str = field(repr=False)
    base_url: str
    model: str
    scope: str
    effort: str | None
    max_tokens: int | None

    @classmethod
    def from_config(cls, config):
        return cls(config.protocol, config.api_key, config.base_url, config.wire_model,
                   config.endpoint_id + "/" + config.wire_model, config.reasoning_effort,
                   config.max_output_tokens)


def _compatible(target, transports):
    options = {}
    if target.effort is not None:
        options["reasoning_effort"] = target.effort
    if target.protocol == "responses":
        options["scope"] = target.scope
    return partial(transports[target.protocol], api_key=target.api_key, base_url=target.base_url,
                   model=target.model, max_tokens=target.max_tokens, **options)


def _native(target, transports):
    return partial(transports["native"], protocol=target.protocol, api_key=target.api_key,
                   base_url=target.base_url, model=target.model, max_tokens=target.max_tokens,
                   scope=target.scope)


def _history(messages, target):
    history(messages, target.protocol, target.scope)


def _responses_history(messages, target):
    response_input(messages, target.scope)


@dataclass(frozen=True, slots=True)
class ModelAdapter:
    bind: Callable
    validate_history: Callable
    catalog: Callable | None = None
    efforts: Callable | None = None

    def __post_init__(self):
        if (not callable(self.bind) or not callable(self.validate_history)
                or any(c is not None and not callable(c) for c in (self.catalog, self.efforts))):
            raise ValueError("模型适配器接口无效")


def _catalog(fetch, provider):
    return fetch(provider.protocol, provider.url, provider.key)


def _efforts(probe, target):
    return probe(target.protocol, target.base_url, target.api_key, target.model)


def _policy(config):
    directory = os.getenv("AGENT_DEEPSEEK_TOKENIZER_DIR", "").strip()
    counter = FlashCounter(Path(directory), config.reasoning_effort) if directory and config.model == FLASH else None
    return CompactPolicy(config.input_token_budget, model=config.model, counter=counter,
                         endpoint_digest=sha256(repr((config.base_url, config.reasoning_effort)).encode()).digest())


@dataclass(frozen=True, slots=True)
class ContextProvider:
    policy: Callable = _policy
    create: Callable = SummaryContext
    view: Callable = request_view
    compact: Callable = should_compact
    summarize_branch: Callable = lambda summarize: summarize


def _context(dependencies):
    return ContextProvider(policy=dependencies["context.policy"], create=dependencies["context.summary"])


def _constant(plugin_id, name, value):
    return Service("builtin." + plugin_id, name, lambda _: value)


def _loop(default):
    return default


def _serial(default):
    return partial(default, serial_tools=True)


BUILTIN_SERVICES = (
    _constant("loop.default", "loop", _loop),
    _constant("loop.serial", "loop", _serial),
    _constant("tools.default", "tools", ToolRegistry),
    _constant("session.disk", "session_store", SessionStore),
    _constant("session.memory", "session_store", MemorySessionStore),
    _constant("context.budget", "context.policy", _policy),
    _constant("context.summary", "context.summary", SummaryContext),
    Service("builtin.context.default", "context", _context, requires=("context.policy", "context.summary")),
    _constant("model.openai", "model.openai", ModelAdapter(_compatible, _history, _catalog, _efforts)),
    _constant("model.responses", "model.responses", ModelAdapter(_compatible, _responses_history, _catalog, _efforts)),
    _constant("model.gemini", "model.gemini", ModelAdapter(_native, _history, _catalog)),
    _constant("model.anthropic", "model.anthropic", ModelAdapter(_native, _history, _catalog)),
)
