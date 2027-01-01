"""解析规划意图。强制项、会话状态和持久化由宿主核对。"""

from coding_agent.plugin_runtime.catalog import CommandAction


def command(args, plan_mode):
    if not args:
        return None, "规划模式已开启" if plan_mode else "规划模式已关闭", None
    if len(args) != 1 or args[0] not in ("on", "off"):
        raise ValueError("用法：/plan [on|off]")
    if args[0] == "on":
        return CommandAction.PLAN_ON, "已进入只读规划模式", None
    return CommandAction.PLAN_OFF, "已恢复预设权限与审批", None


def prompts(ctx):
    ctx.prompts.register("plan", "Plan only. Inspect first. Ask only about unresolved decisions. "
                         "Give the goal, ordered changes, risks, checks and acceptance criteria. "
                         "Do not modify or delegate. Wait for the user to exit plan mode, even after verbal agreement.",
                         order=12)


def register(ctx):
    if ctx.commands:
        ctx.commands.register("plan", ctx.config["help"]["/plan"], command)
    if ctx.prompts and ctx.config["plan_mode"]:
        prompts(ctx)
