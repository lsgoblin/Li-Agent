from coding_agent.plugins.web_tools import RULE, create_web_tool
from .browser import Browser


def register(ctx):
    net = ctx.config["network"]
    tool = Browser(net)
    ctx.config["on_close"](tool.close)
    ctx.tools.register(create_web_tool("browser", tool, net), summary=tool.summary,
                       guidance=RULE + "\n" + tool.guidance)
