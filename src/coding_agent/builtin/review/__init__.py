"""只读审查入口。报告作为普通模型回复保留在会话中。"""

from dataclasses import replace


def command(args, config, store, session_id):
    from ...harness.preset import apply_preset

    if session_id is not None and config.preset != "review":
        raise ValueError("请先 /new 再使用 /review，已有会话保留原预设")
    if config.preset not in (None, "coding", "review") or config.plan_mode:
        raise ValueError("请从新的 Coding 会话启动审查")
    config = apply_preset(replace(config, preset="review", preset_digest=None))
    target = " ".join(args) or "the current workspace"
    return config, "已进入只读审查。核对草稿后发送。", f"Review {target}. Return a prioritized code review report."


def register(ctx):
    ctx.prompts.register("report", "Inspect the requested code and relevant tests using available read-only tools. "
                         "Prioritize correctness, security and regressions. For each supported finding give severity, "
                         "file and line, triggering conditions, impact and a concrete fix. Distinguish evidence from "
                         "assumptions. If no issues are found, say so. Report coverage gaps and unverified behavior. "
                         "Do not change files, execute commands or delegate.", order=12)


def register_command(ctx):
    ctx.commands.register("review", "生成只读审查草稿", command)
