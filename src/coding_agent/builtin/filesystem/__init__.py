"""文件操作声明，执行实现仍由 core 提供。"""

from dataclasses import replace
from functools import partial

from ...core.tools.edit import EDIT
from ...core.tools.read import READ
from ...core.tools.write import WRITE


def register(ctx, workspace, catalog):
    for tool, summary, guidance in (
        (READ, "Read a file.", "Inspect relevant content before changing it."),
        (EDIT, "Edit matching text.", "Use exact matches within the workspace."),
        (WRITE, "Write a file.", "Check the destination before replacing content."),
    ):
        options = {"workspace_root": workspace}
        if tool is READ and catalog is not None:
            options["skill_catalog"] = catalog
        ctx.tools.register(replace(tool, execute=partial(tool.execute, **options)), summary=summary, guidance=guidance)
