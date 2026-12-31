def register(ctx):
    from . import commands
    ctx.resources.register(commands)
