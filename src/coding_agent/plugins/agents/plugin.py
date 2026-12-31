def register(ctx):
    from . import api
    ctx.resources.register(api)
