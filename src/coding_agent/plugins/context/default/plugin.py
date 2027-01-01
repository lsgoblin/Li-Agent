from coding_agent.plugin_runtime.providers import ContextProvider
from coding_agent.host.view import request_view, should_compact


def create(dependencies):
    return ContextProvider(policy=dependencies["context.policy"], create=dependencies["context.summary"],
                           view=request_view, compact=should_compact)


def register(ctx):
    ctx.services.register("context", create)
