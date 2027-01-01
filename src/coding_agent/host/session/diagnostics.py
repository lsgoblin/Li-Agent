"""只从日志结构和已保存的结果提取诊断，不展示命令或输出。"""

import json
import re


def check_context_trace(trace):
    counts = {"before", "after", "estimate", "covered_before", "covered_after"}
    optional_counts = {"summary_input", "target"}
    sources = ("local", "calibrated", "prefix_usage", "tokenizer", "prefix_tokenizer")
    enums = {
        "source": sources, "sent_source": sources, "trigger": ("input_budget", "none"),
        "summary": ("disabled", "not_needed", "no_room", "already_attempted", "prepare_error",
                    "local_overflow", "stream_error", "response_error", "candidate_overflow", "applied"),
    }
    if (not isinstance(trace, dict)
            or type(trace.get("sections_matched", False)) is not bool
            or set(trace) - {"sections_matched"} != counts | optional_counts | set(enums) | {"recovered", "kept", "removed"}
            or type(trace["recovered"]) is not bool
            or any(trace[k] not in values for k, values in enums.items())
            or any(type(trace[k]) is not int or trace[k] < 0 for k in counts | optional_counts
                   if k in counts or trace[k] is not None)):
        raise ValueError("上下文诊断字段无效。")
    for key in ("kept", "removed"):
        if not isinstance(trace[key], list) or any(
            not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int for n in pair)
            or not 1 <= pair[0] <= pair[1] for pair in trace[key]
        ):
            raise ValueError("消息组范围无效。")
    end = 0
    for start, stop in sorted(trace["kept"] + trace["removed"]):
        if start != end + 1:
            raise ValueError("消息组范围不连续。")
        end = stop


# 只认独立的常见检查命令。复合命令的退出码不能证明其中某项检查成功。
_CHECK = re.compile(
    r"^(?:uv run )?(?:(?:python3? -m )?(pytest|unittest|compileall|mypy|ruff)"
    r"|((?:npm|pnpm|yarn|cargo|go) test)|git diff --check)(?=\s|$)"
)


def check_kind(arguments):
    try:
        args = json.loads(arguments)
    except (TypeError, ValueError, RecursionError):
        return None
    command = args.get("command") if isinstance(args, dict) else None
    if not isinstance(command, str) or any(c in command for c in "\n\r;&|`$()<>"):
        return None
    match = _CHECK.match(command.strip())
    if match and not re.search(r"(?:^|\s)(?:--help|-h|--version|--collect-only|--co)(?:\s|$)", command):
        return match[1] or match[2] or "git diff --check"
    return None


def tool_evidence(messages, approved_nodes):
    proposed = approvals = 0
    last_change = None
    last_check = last_exit = None
    calls = {}
    for node, message in enumerate(messages, 1):
        if message["role"] == "assistant":
            calls = {call["id"]: call["function"] for call in message.get("tool_calls") or ()}
            if node + 1 not in approved_nodes:
                proposed += len(calls)
        if message["role"] != "tool":
            continue
        fn = calls.get(message["tool_call_id"])
        if not fn:
            continue
        if fn["name"] in ("edit", "write") and message["content"].startswith(("已修改：", "已创建 ", "已覆盖 ")):
            last_change = node
        if message.get("approval_required"):
            approvals += 1
            continue
        if fn["name"] != "bash":
            continue
        match = re.match(r"(?:工具执行失败：)?exit_code=(-?\d{1,10})\n", message["content"])
        if not match:
            continue
        last_exit = {"node": node, "exit_code": int(match[1]), "approved": node in approved_nodes}
        kind = check_kind(fn.get("arguments"))
        if kind:
            last_check = {**last_exit, "kind": kind}
    return {"proposed": proposed, "approval_required": approvals, "approved_results": len(approved_nodes),
            "last_change": last_change, "last_bash": last_exit, "last_check": last_check}
