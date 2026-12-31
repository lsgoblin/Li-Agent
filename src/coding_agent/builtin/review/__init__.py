"""只读审查入口。报告作为普通模型回复保留在会话中。"""

from ..registry import CommandAction


def command(args, _):
    target = " ".join(args) or "the current workspace"
    draft = f"Review {target}. Return a prioritized code review report."
    return CommandAction.REVIEW, "已进入只读审查。核对草稿后发送。", draft


def register(ctx):
    ctx.prompts.register("report", "Prioritize supported defects by severity. Cite file and line, triggering conditions, "
                         "impact and a concrete fix. Separate assumptions, unspecified behavior and coverage gaps. "
                         "Say when no defects are supported. Do not edit, execute commands or delegate.", order=12)
