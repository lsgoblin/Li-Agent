from ....core.context import SummaryContext


def register(ctx):
    ctx.services.register("context.summary", lambda _: SummaryContext)
