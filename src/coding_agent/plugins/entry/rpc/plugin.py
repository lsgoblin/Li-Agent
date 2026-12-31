"""Only explicit CLI transport selection may request the loopback adapter."""


class RPC:
    route = "rpc", ()

    def __init__(self, verify):
        self.verify = verify

    @property
    def stdio(self):
        self.verify()
        from . import rpc
        self.verify()
        return rpc

    @property
    def tcp(self):
        self.verify()
        from . import rpc_tcp
        self.verify()
        return rpc_tcp


def register(ctx):
    verify = ctx.verify
    ctx.services.register("entry", lambda _: RPC(verify))
