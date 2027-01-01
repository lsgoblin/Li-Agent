from coding_agent.plugins.web_tools import RULE, create_web_tool
from .search import Search


def register(ctx):
    net = ctx.config["network"]
    tool = Search(net)
    ctx.tools.register(create_web_tool("web_search", tool, net), summary=tool.summary,
                       guidance=RULE + "\n" + tool.guidance)
