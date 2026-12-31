from dataclasses import replace
from functools import partial

from .discovery import FIND, GREP, LS


def register(ctx):
    workspace = ctx.config["workspace"]
    for tool, summary, guidance in (
        (GREP, "Search file contents.", "Locate symbols with a focused pattern."),
        (FIND, "Find files.", "Narrow the path pattern."),
        (LS, "List entries.", "Choose a specific directory."),
    ):
        bound = replace(tool, execute=partial(tool.execute, workspace_root=workspace))
        ctx.tools.register(ctx.config["bind"](bound),
                           summary=summary, guidance=guidance + "\nDo not repeat missing-dependency failures. Switch tools or report the gap.")
