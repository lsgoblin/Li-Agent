"""回放父会话的委派关联。调用 ID 只在同一步内唯一。"""

import json
import re


def hide_content(record):
    """父级尚未通过结果策略或已被屏蔽时，只保留状态与定位信息。"""
    return {**record, "body": None, "changes": None, "tests": None, "unresolved": None}


def direct_request(state, header, pending, entry):
    """一条本地命令同时开始用户轮、工具批次和委派，不留可被模型接手的半轮。"""
    if (pending or not state.finished or header["version"] != 2 or not isinstance(entry, dict)
            or set(entry) != {"task", "child_session_id", "turn", "call_id"}
            or not isinstance(entry["task"], str) or not entry["task"].strip()
            or not isinstance(entry["call_id"], str) or not re.fullmatch("manual_[0-9a-f]{32}", entry["call_id"])):
        raise ValueError("无效的定向委派命令")
    child, task = entry["child_session_id"], entry["task"]
    initial = state.next_turn(f"/subagents send {child} {task}")
    args = json.dumps({"task": task, "child_session_id": child}, ensure_ascii=False)
    call = {"id": entry["call_id"], "type": "function", "function": {"name": "delegate_task", "arguments": args}}
    batch = {"step": state.step + 1, "assistant": {"role": "assistant", "content": None, "tool_calls": [call]},
             "tokens_in": state.tokens_in, "tokens_out": state.tokens_out}
    link = {k: v for k, v in entry.items() if k != "task"}
    apply_delegation(header, batch, len(initial.messages), {"version": 2, **link})
    header["delegations"][child]["direct"] = True
    header["mcp_calls"] = {}
    return initial, batch


def apply_delegation(header, pending, offset, entry):
    if (not isinstance(entry, dict) or not pending or "approval_token" in pending
            or header.get("delegated_from") or type(entry.get("version")) is not int or entry["version"] not in (1, 2)):
        raise ValueError("无效的委派记录")
    child = entry.get("child_session_id")
    if not isinstance(child, str) or not re.fullmatch("[0-9a-f]{32}", child):
        raise ValueError("无效的子会话 ID")
    tasks = header["delegations"]
    previous = tasks.get(child)
    fields = {"version", "child_session_id"}
    turn = 1
    if entry["version"] == 2:
        fields.add("turn")
        turn = entry.get("turn")
        if type(turn) is not int or turn < 2:
            raise ValueError("无效的委派轮次")
    if "hidden" in entry:
        # 只允许在原步补交时收紧结果，不能借此替换或重新公开历史正文。
        if (set(entry) != fields | {"hidden"} or entry["hidden"] is not True
                or not previous or previous["turn"] != turn or previous["step"] != pending["step"]
                or previous.get("result", {}).get("body") is None):
            raise ValueError("无效的委派结果屏蔽记录")
        previous["result"] = hide_content(previous["result"])
        return
    if "result" in entry:
        result = entry["result"]
        if (set(entry) != fields | {"result"} or not previous or previous["turn"] != turn
                or previous["step"] != pending["step"]
                or "result" in previous or not isinstance(result, dict)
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
    call = next((c for c in pending["assistant"]["tool_calls"] if c["id"] == call_id), None)
    if (set(entry) != fields | {"call_id"} or not call or call["function"]["name"] != "delegate_task"
            or turn != (previous["turn"] + 1 if previous else 1)
            or any(t["step"] == pending["step"] and t["call_id"] == call_id for t in tasks.values())):
        raise ValueError("委派记录与当前工具请求不匹配")
    args = json.loads(call["function"]["arguments"])
    if not isinstance(args, dict) or not isinstance(args.get("task"), str) or not args["task"].strip():
        raise ValueError("委派任务无效")
    if previous:
        if (set(args) != {"task", "child_session_id"} or args["child_session_id"] != child
                or previous["step"] >= pending["step"] or previous["offset"] >= offset
                or previous.get("result", {}).get("status") != "done"):
            raise ValueError("委派续聊与已交付结果不匹配")
        history = header["delegation_history"]
        history[child] = [*history.get(child, ()), previous]
    elif set(args) != {"task"}:
        raise ValueError("首次委派不能指定子会话")
    tasks[child] = {**entry, "turn": turn, "step": pending["step"], "offset": offset}


def check_turn_binding(header, state, added, binding):
    """调用绑定和子会话的新一轮消息共用一条落盘记录。"""
    old = header.get("delegation_call")
    if (not header.get("delegated_from") or not state.finished or not old
            or len(added) != 1 or added[0].get("role") != "user"
            or not isinstance(binding, list) or len(binding) != 2 or type(binding[0]) is not int
            or binding[0] <= old[0] or not isinstance(binding[1], str) or not binding[1]):
        raise ValueError("无效的子会话续聊绑定")
