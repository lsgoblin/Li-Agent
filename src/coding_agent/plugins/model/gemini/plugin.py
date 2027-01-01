from coding_agent.plugin_runtime.providers import ModelAdapter
from ..adapters import catalog, native, validate


def register(ctx):
    ctx.services.register("model.gemini", lambda _: ModelAdapter(native, validate, catalog))
