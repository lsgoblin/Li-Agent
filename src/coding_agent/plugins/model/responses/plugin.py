from agent_ai.responses import response_input

from coding_agent.plugin_runtime.providers import ModelAdapter
from ..adapters import catalog, compatible, efforts


def bind(target, transports):
    return compatible(target, transports, scope=target.scope)


def validate(messages, target):
    response_input(messages, target.scope)


def register(ctx):
    ctx.services.register("model.responses", lambda _: ModelAdapter(bind, validate, catalog, efforts))
