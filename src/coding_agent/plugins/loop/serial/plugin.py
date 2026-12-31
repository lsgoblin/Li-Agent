from functools import partial


def serial(run):
    return partial(run, serial_tools=True)


def register(ctx):
    ctx.services.register("loop", lambda _: serial)
