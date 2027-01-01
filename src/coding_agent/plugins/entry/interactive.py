"""Load the shared terminal session only for a selected interactive entry."""


class Interactive:
    def __init__(self, verify):
        self.verify = verify

    async def launch(self, config, **options):
        self.verify()
        from .terminal import chat
        self.verify()
        return await chat(config, frontend=self, **options)
