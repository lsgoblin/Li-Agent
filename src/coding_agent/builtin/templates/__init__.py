"""注册可信模板发现，沿用宿主的参数解析和输入预检。"""


def register(ctx):
    from ...core.prompt_templates import _scan_templates
    ctx.resources.register(_scan_templates)
