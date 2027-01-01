"""已暂停 Bash 或 MCP 请求的精确绑定；模型工具 Schema 不包含审批参数。"""

import hashlib
import json
import re
from pathlib import Path

from agent_core.state import AgentState
from coding_agent.host.safety import Decision, SafetyPolicy
from coding_agent.host.shell.bash_input import validate_arguments, execution_arguments


class StaleApprovalError(ValueError):
    """决定引用的审批绑定已经失效。"""


# 此字段集固定既有审批契约。未来的日志、运行时属性不能隐式改变待批请求的标识。
_BINDING_FIELDS = (
    "messages", "step", "tokens_in", "tokens_out", "recent_actions", "finished", "stop_reason",
    "summary", "summary_until", "summary_error", "session_id", "turn_start_step", "context_error",
    "summary_pending_until", "summary_attempted_until", "summary_stage", "summary_missing_usage", "prompt_sample",
)


def _binding_state(state: AgentState) -> dict:
    return {name: getattr(state, name) for name in _BINDING_FIELDS}


def approval_request(state: AgentState, workspace: str | None, shell: str | None, *, check_policy: bool = True, execution_binding: dict | None = None, allow_unbound: bool = False) -> dict:
    if state.stop_reason != "requires_approval" or not workspace or (check_policy and not Path(workspace).is_dir()):
        raise ValueError("当前会话没有可审批的暂停请求或有效工作区。")
    assistant = next((m for m in reversed(state.messages) if m.get("tool_calls")), None)
    if assistant is None:
        raise ValueError("没有可绑定的工具请求。")
    calls = {c["id"]: c for c in assistant["tool_calls"]}
    results = [m for m in state.messages[-len(calls):] if m.get("approval_required") is True]
    if len(results) != 1 or results[0].get("tool_call_id") not in calls:
        raise ValueError("缺少唯一的结构化审批标记；旧日志请人工核对，不能自动执行。")
    call = calls[results[0]["tool_call_id"]]
    if results[0].get("approval_contract") == 4:
        marker = results[0]
        name = call["function"]["name"]
        args = json.loads(call["function"]["arguments"])
        if (shell is not None or execution_binding is not None or not isinstance(args, dict)
                or marker.get("approval_permissions") not in ("default", "full-access")
                or not isinstance(marker.get("approval_binding"), str)
                or not re.fullmatch(r"mcp__[a-z][a-z0-9_-]*?__[a-zA-Z0-9_-]+", name)
                or not re.fullmatch(r"[0-9a-f]{64}:[0-9a-f]{64}", marker.get("approval_binding", ""))):
            raise ValueError("MCP 审批绑定无效。")
        workspace = str(Path(workspace).resolve())
        data = json.dumps([_binding_state(state), workspace], sort_keys=True, allow_nan=False)
        return {"approval_contract": 4, "approval_binding": marker["approval_binding"],
                "approval_permissions": marker["approval_permissions"], "workspace": workspace,
                "token": hashlib.sha256(data.encode()).hexdigest(), "call": call, "arguments": args}
    if not isinstance(shell, str) or not Path(shell).is_absolute():
        raise ValueError("审批需要明确的 Bash 绝对路径。")
    if call["function"]["name"] != "bash":
        raise ValueError("该请求不支持 Bash 审批。")
    args = json.loads(call["function"]["arguments"])
    validate_arguments(args, allow_legacy=True)
    if "approval_contract" in results[0] and (type(results[0]["approval_contract"]) is not int
                                             or results[0]["approval_contract"] not in (2, 3, 5)):
        raise ValueError("未知的审批参数契约，请人工核对请求。")
    if results[0].get("approval_contract") in (2, 3, 5):
        validate_arguments(args)
    if execution_binding is not None:
        if (not isinstance(execution_binding, dict) or set(execution_binding) != {"command", "cwd", "shell", "env_sha256", "operations"}
            or any(not isinstance(v, str) for v in execution_binding.values())
            or not Path(execution_binding["cwd"]).is_absolute() or not Path(execution_binding["shell"]).is_absolute()
            or len(execution_binding["env_sha256"]) != 64):
            raise ValueError("实际执行绑定无效。")
        validate_arguments({"command": execution_binding["command"]})
    if results[0].get("approval_contract") in (3, 5) and execution_binding is None and not allow_unbound:
        raise ValueError("新版审批必须绑定实际执行上下文。")
    workspace = str(Path(workspace).resolve())
    if check_policy:
        raw = SafetyPolicy(workspace).check_command(args["command"])
        actual = raw if execution_binding is None else SafetyPolicy(execution_binding["cwd"]).check_command(execution_binding["command"])
        if raw is Decision.DENY or actual is Decision.DENY or Decision.ASK not in (raw, actual):
            raise ValueError("该命令不属于可审批的 ASK 请求；拒绝规则不能被批准绕过。")
    payload = {"state": _binding_state(state), "workspace": workspace, "shell": shell}
    if state.prompt_sample is None:  # 保持既有审批快照的绑定字节不变。
        payload["state"].pop("prompt_sample")
    if execution_binding is not None:
        payload["execution_binding"] = execution_binding
    token = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {"approval_permissions": results[0].get("approval_permissions", "default"),
            "approval_contract": results[0].get("approval_contract"), "token": token, "call": call, "arguments": args, "workspace": workspace, "shell": shell,
            "execution_arguments": execution_arguments(args, contract=results[0].get("approval_contract")),
            **({"execution_binding": execution_binding} if execution_binding is not None else {})}


def approved_messages(request: dict, content: str) -> list[dict]:
    call = request["call"]
    new_call = {**call, "id": "approved_" + request["token"][:24]}
    return [
        {"role": "user", "content": f"用户明确批准执行此前暂停的 {call['function']['name']} 请求 {call['id']}，本次批准仅适用于该请求。"},
        {"role": "assistant", "content": None, "reasoning_content": "", "tool_calls": [new_call]},
        {"role": "tool", "tool_call_id": new_call["id"], "content": content},
    ]
