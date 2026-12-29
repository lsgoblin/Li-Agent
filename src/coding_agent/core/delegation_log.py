"""回放父会话的委派关联。调用 ID 只在同一步内唯一。"""

import re


def apply_delegation(header, pending, offset, entry):
    if (not isinstance(entry, dict) or not pending or "approval_token" in pending
            or header.get("delegated_from") or type(entry.get("version")) is not int or entry["version"] != 1):
        raise ValueError("无效的委派记录")
    child = entry.get("child_session_id")
    if not isinstance(child, str) or not re.fullmatch("[0-9a-f]{32}", child):
        raise ValueError("无效的子会话 ID")
    tasks = header["delegations"]
    if "result" in entry:
        result = entry["result"]
        if (set(entry) != {"version", "child_session_id", "result"}
                or child not in tasks or tasks[child]["step"] != pending["step"]
                or "result" in tasks[child] or not isinstance(result, dict)
                or set(result) != {"status", "stop_reason", "body", "elapsed_ms", "changes",
                                   "tests", "evidence", "unresolved"}
                or result["status"] not in ("done", "failed", "cancelled", "timed_out")
                or type(result["elapsed_ms"]) is not int or result["elapsed_ms"] < 0
                or any(value is not None and not isinstance(value, str)
                       for key, value in result.items() if key != "elapsed_ms")):
            raise ValueError("无效或重复的委派结果")
        tasks[child]["result"] = result
        return
    call_id = entry.get("call_id")
    if (set(entry) != {"version", "child_session_id", "call_id"} or child in tasks
            or not any(call["id"] == call_id and call["function"]["name"] == "delegate_task"
                       for call in pending["assistant"]["tool_calls"])
            or any(t["step"] == pending["step"] and t["call_id"] == call_id for t in tasks.values())):
        raise ValueError("委派记录与当前工具请求不匹配")
    tasks[child] = {**entry, "step": pending["step"], "offset": offset}
