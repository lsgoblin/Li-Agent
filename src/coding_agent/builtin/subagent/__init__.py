from ...tools.subagent import DELEGATE_TASK, create_delegate_tool


def register(ctx):
    ctx.tools.register(create_delegate_tool(), summary="Delegate one independent outcome.",
                       guidance="Specify scope, limits and evidence. Use findings without rereading unless stale, "
                       "incomplete, conflicting or high-impact. Verify changes and tests.")
