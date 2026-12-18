"""只注册目录提供者。显式展开继续由宿主核对授权和内容指纹。"""


def register(ctx):
    from ...core.skills import _scan_skills
    ctx.resources.register(_scan_skills)
