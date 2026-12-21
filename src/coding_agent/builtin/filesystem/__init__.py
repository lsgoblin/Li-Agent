"""文件操作声明，执行实现仍由 core 提供。"""

from dataclasses import replace
from functools import partial

from ...core.tools.edit import EDIT
from ...core.tools.read import READ
from ...core.tools.write import WRITE


def register(ctx, workspace, catalog):
    for tool, summary, guidance in (
        (READ, "Read lines.", "Use offset (1-based) and limit. Reuse current text."),
        (EDIT, "Edit workspace text.", "Match old_string once, exactly."),
        (WRITE, "Write whole files.", "Check the target."),
    ):
        options = {"workspace_root": workspace}
        if tool is READ and catalog is not None:
            options["skill_catalog"] = catalog
        ctx.tools.register(replace(tool, execute=partial(tool.execute, **options)), summary=summary, guidance=guidance)
