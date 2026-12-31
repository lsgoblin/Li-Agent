def register(ctx):
    ctx.services.register("loop", lambda _: lambda run: run)
