from coding_agent.plugin_runtime.providers import ModelAdapter
from ..adapters import catalog, compatible, efforts, validate


def register(ctx):
    ctx.services.register("model.openai", lambda _: ModelAdapter(compatible, validate, catalog, efforts))
