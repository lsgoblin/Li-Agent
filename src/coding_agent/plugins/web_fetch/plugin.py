from coding_agent.plugins.web_tools import RULE, create_web_tool
from .fetch import Fetch


def register(ctx):
    net = ctx.config["network"]
    tool = Fetch(net)
    ctx.tools.register(create_web_tool("web_fetch", tool, net), summary=tool.summary,
                       guidance=RULE + "\n" + tool.guidance)
