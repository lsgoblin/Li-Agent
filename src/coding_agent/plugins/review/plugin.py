"""只读审查入口。报告作为普通模型回复保留在会话中。"""

from coding_agent.plugin_runtime.catalog import CommandAction


def command(args, _):
    target = " ".join(args) or "the current workspace"
    draft = f"Review {target}. Return a prioritized code review report."
    return CommandAction.USE_PRESET, "已进入只读审查。核对草稿后发送。", draft


def prompts(ctx):
    ctx.prompts.register("report", "Prioritize supported defects by severity. Cite file and line, triggering conditions, "
                         "impact and a concrete fix. Separate assumptions, unspecified behavior and coverage gaps. "
                         "Say when no defects are supported. Do not edit, execute commands or delegate.", order=12)


def register(ctx):
    if ctx.commands:
        ctx.commands.register("review", ctx.config["help"]["/review"], command)
    if ctx.prompts and ctx.config["preset"] == "review":
        prompts(ctx)
