from ...tools.subagent import DELEGATE_TASK, create_delegate_tool


def register(ctx):
    ctx.tools.register(create_delegate_tool(), summary="Delegate one independent outcome.",
                       guidance="Honor explicit role/model. Choose explore to locate code, plan for design, review "
                       "to find defects (all read-only), coding for edits, test for tests. Omit model unless requested. "
                       "Delegate promptly with scope, "
                       "limits and evidence. Use findings without rereading unless stale, incomplete, conflicting "
                       "or high-impact. Verify changes and tests.")
