from coding_agent.plugin_runtime.providers import ContextProvider
from ....core.context import request_view, should_compact


def create(dependencies):
    return ContextProvider(policy=dependencies["context.policy"], create=dependencies["context.summary"],
                           view=request_view, compact=should_compact)


def register(ctx):
    ctx.services.register("context", create)
