from . import project


def register(ctx):
    if ctx.resources:
        from . import commands
        ctx.resources.register(commands)
    elif ctx.tools:
        project.register(ctx)
    elif ctx.prompts:
        project.prompts(ctx)
