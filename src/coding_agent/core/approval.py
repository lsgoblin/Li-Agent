"""已暂停 Bash 请求的精确绑定；模型工具 Schema 不包含审批参数。"""

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from agent_core.state import AgentState
from .safety import Decision, SafetyPolicy


def approval_request(state: AgentState, workspace: str | None, shell: str, *, check_policy: bool = True) -> dict:
    if state.stop_reason != "requires_approval" or not workspace or (check_policy and not Path(workspace).is_dir()):
        raise ValueError("当前会话没有可审批的暂停请求或有效工作区。")
    if not isinstance(shell, str) or not Path(shell).is_absolute():
        raise ValueError("审批需要明确的 Bash 绝对路径。")
    assistant = next((m for m in reversed(state.messages) if m.get("tool_calls")), None)
    if assistant is None:
        raise ValueError("没有可绑定的工具请求。")
    calls = {c["id"]: c for c in assistant["tool_calls"]}
    results = [m for m in state.messages[-len(calls):] if m.get("approval_required") is True]
    if len(results) != 1 or results[0].get("tool_call_id") not in calls:
        raise ValueError("缺少唯一的结构化审批标记；旧日志请人工核对，不能自动执行。")
    call = calls[results[0]["tool_call_id"]]
    if call["function"]["name"] != "bash":
        raise ValueError("当前仅支持 Bash 命令审批。")
    args = json.loads(call["function"]["arguments"])
    if (not isinstance(args, dict) or set(args) - {"command", "timeout_sec"}
        or not isinstance(args.get("command"), str) or not args["command"].strip()
        or "\x00" in args["command"] or type(args.get("timeout_sec", 60)) is not int
        or args.get("timeout_sec", 60) < 1):
        raise ValueError("待审批参数无效。")
    workspace = str(Path(workspace).resolve())
    if check_policy and SafetyPolicy(workspace).check_command(args["command"]) is not Decision.ASK:
        raise ValueError("该命令不属于可审批的 ASK 请求；拒绝规则不能被批准绕过。")
    payload = {"state": asdict(state), "workspace": workspace, "shell": shell}
    token = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {"token": token, "call": call, "arguments": args, "workspace": workspace, "shell": shell}


def approved_messages(request: dict, content: str) -> list[dict]:
    call = request["call"]
    new_call = {**call, "id": "approved_" + request["token"][:24]}
    return [
        {"role": "user", "content": f"用户明确批准执行此前暂停的 bash 请求 {call['id']}，本次批准仅适用于该请求。"},
        {"role": "assistant", "content": None, "reasoning_content": "", "tool_calls": [new_call]},
        {"role": "tool", "tool_call_id": new_call["id"], "content": content},
    ]
