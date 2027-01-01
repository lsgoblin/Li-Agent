from coding_agent.host.session.store import SessionStore


def register(ctx):
    ctx.services.register("session_store", lambda _: SessionStore)
