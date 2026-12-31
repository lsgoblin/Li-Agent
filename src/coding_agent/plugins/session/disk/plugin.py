from ....core.session import SessionStore


def register(ctx):
    ctx.services.register("session_store", lambda _: SessionStore)
