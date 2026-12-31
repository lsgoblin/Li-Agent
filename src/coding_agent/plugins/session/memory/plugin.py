from ....core.memory_session import MemorySessionStore


def register(ctx):
    ctx.services.register("session_store", lambda _: MemorySessionStore)
