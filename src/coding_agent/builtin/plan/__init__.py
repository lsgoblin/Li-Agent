"""规划模式只切换宿主限制，不修改原预设或授权。"""

def command(args, config, store, session_id):
    if not args:
        return config, "规划模式已开启" if config.plan_mode else "规划模式已关闭", None
    if len(args) != 1 or args[0] not in ("on", "off"):
        raise ValueError("用法：/plan [on|off]")
    enabled = args[0] == "on"
    if not enabled and config.host_plan_mode:
        raise ValueError("宿主强制开启规划模式，不能通过 /plan off 解除")
    if enabled and config.required_plugins:
        raise ValueError("规划模式无法停用预设必需插件，请新建独立会话")
    if session_id:
        store.set_plan_mode(session_id, enabled)
    return config.with_session_plan(enabled), "已进入只读规划模式" if enabled else "已恢复预设权限与审批", None


def register(ctx):
    ctx.prompts.register("plan", "Plan only. Inspect first. Ask only about unresolved decisions. "
                         "Give the goal, ordered changes, risks, checks and acceptance criteria. "
                         "Do not modify or delegate. Wait for the user to exit plan mode, even after verbal agreement.",
                         order=12)


def register_command(ctx):
    ctx.commands.register("plan", "切换规划模式", command)
