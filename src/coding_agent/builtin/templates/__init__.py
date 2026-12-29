"""注册可信模板发现，沿用宿主的参数解析和输入预检。"""


def register(ctx, *, scan):
    ctx.resources.register(scan)
