from dataclasses import replace
from functools import partial

from ...core.tools.discovery import FIND, GREP, LS


def register(ctx, workspace):
    for tool, summary, guidance in (
        (GREP, "Search file contents.", "Use a focused pattern."),
        (FIND, "Find files.", "Narrow the search with a glob."),
        (LS, "List a directory.", "Inspect the target directory first."),
    ):
        ctx.tools.register(replace(tool, execute=partial(tool.execute, workspace_root=workspace)),
                           summary=summary, guidance=guidance)
