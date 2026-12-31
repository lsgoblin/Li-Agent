"""Shared transport binding and history checks for official model adapters."""

from functools import partial

from agent_ai.native import history


def compatible(target, transports, **options):
    if target.effort is not None:
        options["reasoning_effort"] = target.effort
    return partial(transports[target.protocol], api_key=target.api_key, base_url=target.base_url,
                   model=target.model, max_tokens=target.max_tokens, **options)


def native(target, transports):
    return partial(transports["native"], protocol=target.protocol, api_key=target.api_key,
                   base_url=target.base_url, model=target.model, max_tokens=target.max_tokens,
                   scope=target.scope)


def validate(messages, target):
    history(messages, target.protocol, target.scope)


def catalog(fetch, provider):
    return fetch(provider.protocol, provider.url, provider.key)


def efforts(probe, target):
    return probe(target.protocol, target.base_url, target.api_key, target.model)
