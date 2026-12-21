"""默认英文编程角色。"""


def register(ctx, *, writable=True, delegated=False):
    ctx.prompts.register("identity", "You are a terminal coding assistant.", order=0)
    workflow = "Respect scope, format and project rules (most specific first)."
    if writable:
        workflow += " Preserve unrelated work. Make minimal, complete changes and verify them."
    ctx.prompts.register("workflow", workflow + " Report results and gaps.", order=10)
    if writable and not delegated:
        ctx.prompts.register("progress", "On long tasks, briefly report progress and next steps if the format allows.", order=13)
