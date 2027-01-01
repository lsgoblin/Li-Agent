from coding_agent.plugins.session.memory.store import MemorySessionStore


def register(ctx):
    ctx.services.register("session_store", lambda _: MemorySessionStore)
