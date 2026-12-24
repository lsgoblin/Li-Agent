"""文件工具注册与工作区绑定。"""

from dataclasses import replace
from functools import partial

from ...tools.filesystem.edit import EDIT
from ...tools.filesystem.read import READ
from ...tools.filesystem.read_image import READ_IMAGE
from ...tools.filesystem.write import WRITE


def register(ctx, workspace, catalog):
    for tool, summary, guidance in (
        (READ, "Read lines.", "Use offset (1-based) and limit. Reuse current text."),
        (READ_IMAGE, "Inspect local images.", "Use existing screenshots for visual feedback. "
         "When allowed, save fresh screenshots and crops under .li-checks/ in the workspace, "
         "not in /tmp. Read them by relative path to verify changes."),
        (EDIT, "Edit workspace text.", "Match old_string once, exactly."),
        (WRITE, "Write whole files.", "Check the target."),
    ):
        options = {"workspace_root": workspace}
        if tool is READ and catalog is not None:
            options["skill_catalog"] = catalog
        ctx.tools.register(replace(tool, execute=partial(tool.execute, **options)), summary=summary, guidance=guidance)
