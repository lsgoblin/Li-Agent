"""JSONL 会话记录的编码、校验和回放。只处理传入的状态与字节，不打开存储。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
import math
from pathlib import Path
import re
from typing import Any, NamedTuple

from agent_core.state import AgentState, PROTECTED_STOPS
from coding_agent.host.budgets import BUDGET_FIELDS

from coding_agent.host.session.approval import approval_request, approved_messages
from coding_agent.core.context import PROMPT_CATEGORIES, group_messages
from coding_agent.host.session.delegation_log import (
    apply_delegation, check_turn_binding, direct_request, group_delivery, group_request, group_stop, validate_profile,
)
from coding_agent.host.session.diagnostics import check_context_trace
from coding_agent.host.images import validate_image_records, validate_tool_images
from coding_agent.host.session.input_history import display_user_message


# v1 完整快照和 v2 增量共用字段顺序。新增运行态属性不会改变日志格式。
_STATE_FIELDS = (
    "messages", "step", "tokens_in", "tokens_out", "recent_actions", "finished", "stop_reason",
    "summary", "summary_until", "summary_error", "session_id", "turn_start_step", "context_error",
    "summary_pending_until", "summary_attempted_until", "summary_stage", "summary_missing_usage", "prompt_sample",
)


def snapshot_fields(state: AgentState) -> dict[str, Any]:
    return {name: getattr(state, name) for name in _STATE_FIELDS}


def encode(records) -> bytes:
    return "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")


class UncertainSessionError(RuntimeError):
    """工具可能已执行但尚未保存结果，禁止自动重放。"""


class SessionSnapshot(NamedTuple):
    """一次回放的独立结果。先按入口规则检查元数据，再用 load 检查未决工具。"""

    state: AgentState
    valid_end: int
    header: dict[str, Any]
    pending: dict[str, Any] | None

    def load(self, *, allow_pending: bool = False) -> AgentState:
        if self.pending is not None:
            if not allow_pending:
                raise UncertainSessionError(
                    f"第 {self.pending['step']} 步工具可能已执行但结果未落盘；请先人工核对，禁止自动重放。"
                )
            self.state.finished = False
            self.state.stop_reason = "interrupted_tools"
        return self.state

    def branch_info(self):
        return {"source": self.header.get("branch_summary_source"),
                "result": self.header.get("branch_summary_result"), "summaries": self.header["branch_summaries"]}


def _logged_user_message(content: str, record: dict) -> dict:
    message = {"role": "user", "content": content}
    if "workspace_files" in record:
        if record["workspace_files"] is not True:
            raise ValueError("无效的工作区文件引用标记。")
        message["workspace_files"] = True
    if "images" in record:
        validate_image_records(record["images"])
        message["images"] = record["images"]
    return message


def decode_state(data: dict[str, Any], task: str, session_id: str) -> AgentState:
    names = set(_STATE_FIELDS)
    if isinstance(data, dict):
        data = {"context_error": "", "summary_pending_until": 0, "summary_attempted_until": 0,
                "summary_missing_usage": 0, "summary_stage": "", "prompt_sample": None, **data}
    # Day 3/4 快照缺少本轮起点，原单轮预算从累计第 0 步开始。
    if isinstance(data, dict) and set(data) == names - {"turn_start_step"}:
        data = {**data, "turn_start_step": 0}
    if not isinstance(data, dict) or set(data) != names:
        raise ValueError("会话快照字段不完整或不受支持。")
    return _validate_state(AgentState(**data), task, session_id)


def _validate_state(state: AgentState, task: str, session_id: str) -> AgentState:
    for name in ("step", "tokens_in", "tokens_out", "summary_until", "turn_start_step",
                 "summary_pending_until", "summary_attempted_until", "summary_missing_usage"):
        value = getattr(state, name)
        if type(value) is not int or value < 0:
            raise ValueError(f"无效的状态字段：{name}。")
    if state.turn_start_step > state.step:
        raise ValueError("本轮起始步数不能超过累计步数。")
    for name in ("stop_reason", "summary", "summary_error", "context_error", "session_id"):
        if not isinstance(getattr(state, name), str):
            raise ValueError(f"无效的状态字段：{name}。")
    if type(state.finished) is not bool:
        raise ValueError("finished 必须是布尔值。")
    if state.finished != (state.stop_reason == "done"):
        raise ValueError("完成标记与停止原因不一致。")
    if (
        not isinstance(state.recent_actions, list)
        or any(not isinstance(item, str) for item in state.recent_actions)
    ):
        raise ValueError("无效的近期动作记录。")
    if (
        not isinstance(state.messages, list)
        or any(not isinstance(item, dict) for item in state.messages)
    ):
        raise ValueError("无效的消息历史。")
    groups = group_messages(state.messages)
    if any("approval_required" in m and (m["role"] != "tool" or m["approval_required"] is not True)
           for m in state.messages):
        raise ValueError("审批标记只能位于工具结果中且必须为 true。")
    if any("approval_created_ns" in m and (not m.get("approval_required")
            or type(m["approval_created_ns"]) is not int or m["approval_created_ns"] <= 0)
           for m in state.messages):
        raise ValueError("无效的审批时间标记。")
    if any("approval_permissions" in m and (m.get("approval_required") is not True
            or m["approval_permissions"] not in ("default", "workspace-write", "full-access"))
           for m in state.messages):
        raise ValueError("无效的审批权限标记。")
    if any("approval_contract" in m and (m.get("approval_required") is not True
            or type(m["approval_contract"]) is not int or m["approval_contract"] not in (2, 3, 4, 5))
           for m in state.messages):
        raise ValueError("无效的审批参数契约。")
    if any("workspace_files" in m and (m["role"] != "user" or m["workspace_files"] is not True)
           for m in state.messages):
        raise ValueError("工作区文件引用标记只能位于用户消息中且必须为 true。")
    for head, *results in groups:
        if "images" in head:
            if head["role"] != "user":
                raise ValueError("图片记录只能位于用户消息或图片工具结果中。")
            validate_image_records(head["images"])
        if results:
            calls = {call["id"]: call.get("function", {}) for call in head["tool_calls"]}
            for result in results:
                if result.get("approval_contract") == 4 or "approval_binding" in result:
                    if (result.get("approval_contract") != 4
                            or result.get("approval_permissions") not in ("default", "full-access")
                            or not calls[result["tool_call_id"]]["name"].startswith("mcp__")
                            or not isinstance(result.get("approval_binding"), str)
                            or not re.fullmatch(r"[0-9a-f]{64}:[0-9a-f]{64}", result["approval_binding"])):
                        raise ValueError("无效的 MCP 审批标记。")
                if "images" in result:
                    function = calls[result["tool_call_id"]]
                    valid = function.get("name") == "read_image"
                    if function.get("name") == "browser":
                        arguments = json.loads(function.get("arguments", "{}"))
                        valid = isinstance(arguments, dict) and arguments.get("action") == "screenshot"
                    if not valid or result.get("approval_required"):
                        raise ValueError("图片工具结果与调用不符。")
                    validate_tool_images(result["images"])
    initial_task = next(
        (m.get("content") for m in state.messages if m.get("role") == "user"), None,
    )
    if initial_task != task:
        raise ValueError("快照的初始任务与会话不一致。")

    boundaries = {0}
    size = 0
    latest_start = 0
    for group in groups:
        if group[0]["role"] != "system":
            latest_start = size
        size += len(group)
        boundaries.add(size)
    if (
        state.summary_until not in boundaries
        or state.summary_until > latest_start
        or bool(state.summary) != bool(state.summary_until)
    ):
        raise ValueError("摘要覆盖范围必须保留最新完整消息组。")
    if (state.summary_stage not in ("", "pending", "retry_wait", "prepare_error", "stream_error",
                                     "cancelled", "response_error", "local_overflow", "candidate_overflow")
            or bool(state.summary_stage) != bool(state.summary_pending_until)
            or state.summary_attempted_until not in boundaries
            or state.summary_pending_until not in boundaries
            or state.summary_pending_until and not (
                state.summary_until < state.summary_pending_until <= latest_start
                and state.summary_until <= state.summary_attempted_until <= state.summary_pending_until)
            or not state.summary_pending_until and state.summary_attempted_until not in (0, state.summary_until)):
        raise ValueError("摘要尝试范围或待处理边界无效。")
    if state.session_id not in ("", session_id):
        raise ValueError("快照的会话 ID 不一致。")
    return replace(state, session_id=session_id)


def _expand_checkpoint(old: AgentState, record: dict[str, Any]) -> dict[str, Any]:
    base, changes = record["base"], record["state"]
    data = snapshot_fields(old)
    if (
        not isinstance(base, list) or len(base) != 2 or any(type(n) is not int for n in base)
        or base[0] != len(old.messages) or not 0 <= base[1] <= len(old.recent_actions)
        or not isinstance(changes, dict) or changes.keys() - (data.keys() - {"session_id"})
        or not isinstance(changes.get("messages"), list)
        or not isinstance(changes.get("recent_actions"), list)
    ):
        raise ValueError("增量快照字段或前缀无效。")
    data.update(changes)
    data["messages"] = old.messages + changes["messages"]
    data["recent_actions"] = old.recent_actions[:base[1]] + changes["recent_actions"]
    return data


def _check_transition(old: AgentState, new: AgentState, header: dict, pending: dict | None) -> list[dict]:
    added = new.messages[len(old.messages):]
    if header.get("navigation_pending") and (len(added) != 1 or added[0].get("role") != "user"):
        raise ValueError("历史节点等待新的继续要求，禁止自动执行。")
    if (
        new.step < old.step
        or new.tokens_in < old.tokens_in
        or new.tokens_out < old.tokens_out
        or new.messages[:len(old.messages)] != old.messages
    ):
        raise ValueError("快照的步数、用量或完整历史发生倒退。")
    if any(m.get("role") == "user" for m in added):
        if (
            len(added) != 1 or added[0].get("role") != "user"
            or not isinstance(added[0].get("content"), str)
            or not added[0]["content"].strip()
        ):
            raise ValueError("新轮必须从正常完成快照追加一条用户消息。")
        expected = (
            old.steer(added[0]["content"])
            if old.stop_reason == "steered"
            else old.next_turn(added[0]["content"])
        )
        expected.messages[-1] = _logged_user_message(added[0]["content"], added[0])
        if new != expected:
            raise ValueError("追加用户消息时状态转换无效。")
    elif (
        new.turn_start_step != old.turn_start_step
        or (old.finished and not new.finished)
    ):
        raise ValueError("不能在恢复时重置本轮起点或完成状态。")
    if pending is not None:
        _completes(old, new, pending)
        if "group_id" in pending and new != group_delivery(old, header, pending):
            raise UncertainSessionError("委派组快照与完整有序结果不匹配。")
    return added


def _completes(old: AgentState, new: AgentState, pending: dict[str, Any]) -> None:
    if "approval_token" in pending:
        raise UncertainSessionError("已批准工具结果未确认，不能用普通快照清除。")
    index = len(old.messages)
    if (
        new.step < pending["step"] or len(new.messages) <= index
        or new.messages[index] != pending["assistant"]
        or new.tokens_in < pending["tokens_in"] or new.tokens_out < pending["tokens_out"]
    ):
        raise UncertainSessionError("完整快照缺少待完成工具请求及其结果。")


def checked_pending(data: Any, state: AgentState) -> dict[str, Any]:
    if not isinstance(data, dict) or set(data) != {"step", "assistant", "tokens_in", "tokens_out"}:
        raise ValueError("无效的工具执行前记录。")
    if type(data["step"]) is not int or data["step"] <= state.step:
        raise ValueError("无效的待完成工具步数。")
    for name in ("tokens_in", "tokens_out"):
        if type(data[name]) is not int or data[name] < getattr(state, name):
            raise ValueError("待完成工具记录的用量无效。")
    assistant = data["assistant"]
    calls = assistant.get("tool_calls") if isinstance(assistant, dict) else None
    if not isinstance(assistant, dict) or assistant.get("role") != "assistant" or not isinstance(calls, list) or not calls:
        raise ValueError("待完成记录缺少工具请求。")
    ids = set()
    for call in calls:
        call_id = call.get("id") if isinstance(call, dict) else None
        function = call.get("function") if isinstance(call, dict) else None
        if (
            not isinstance(call_id, str) or not call_id or call_id in ids
            or not isinstance(function, dict) or not isinstance(function.get("name"), str)
            or not function["name"] or not isinstance(function.get("arguments"), str)
        ):
            raise ValueError("待完成记录的工具调用无效。")
        ids.add(call_id)
    return data


def parse(session_id: str, data: bytes) -> SessionSnapshot:
    return replay(session_id, BytesIO(data))


def replay(session_id, lines, records=None):
    line = next(lines, b"")
    if not line.endswith(b"\n") or not isinstance(header := json.loads(line.decode("utf-8")), dict):
        raise ValueError("会话缺少完整头记录。")
    if records is not None:
        records.append(header.copy())
    valid_end = len(line)
    # 以下字段仅由日志回放派生，不能信任导入头记录中的同名值。
    for key in ("draft_prompt", "navigation_pending", "branch_summary_source",
                "branch_summary_result", "request_info", "request_info_usage", "selected_model", "endpoint_id"):
        header.pop(key, None)
    header["mcp_calls"] = {}
    header["delegations"] = {}
    header["delegation_history"] = {}
    header["delegation_groups"] = {}
    header.pop("group_end", None)
    header.pop("group_call", None)
    header["delegation_turn"] = 1
    header["delegation_start"] = 0
    for key in ("timeline", "approved_nodes", "request_metrics", "execution_metrics", "branch_summaries"):
        header[key] = []
    if (
        type(header.get("version")) is not int
        or header["version"] not in (1, 2)
        or header.get("session_id") != session_id
        or not isinstance(header.get("task"), str)
        or not header["task"].strip()
    ):
        raise ValueError("会话头记录无效或版本不受支持。")
    if "initial_endpoint" in header:
        endpoint = header["initial_endpoint"]
        if not isinstance(endpoint, str) or not re.fullmatch("[0-9a-f]{64}", endpoint):
            raise ValueError("初始服务商端点记录无效。")
        header["endpoint_id"] = endpoint
    if "workspace" in header and (
        not isinstance(header["workspace"], str) or not Path(header["workspace"]).is_absolute()
    ):
        raise ValueError("会话工作区必须是绝对路径。")
    if type(header.get("plan_mode", False)) is not bool:
        raise ValueError("规划模式无效")
    if "delegated_from" in header:
        validate_delegated_from(session_id, header["delegated_from"])
    if "child_profile" in header:
        validate_profile(header["child_profile"])
        if not header.get("delegated_from") or not header.get("delegation_scope"):
            raise ValueError("子 Agent 绑定缺少委派来源。")
    if "group_member" in header:
        scope = header.get("delegation_scope")
        member = header["group_member"]
        call = header.get("delegation_call")
        if (not isinstance(member, dict) or set(member) != {"group_id", "item_id"}
                or not isinstance(member["group_id"], str) or not re.fullmatch("[0-9a-f]{32}", member["group_id"])
                or not isinstance(member["item_id"], str) or not re.fullmatch(r"[\w-]{1,64}", member["item_id"])
                or not isinstance(scope, dict) or scope.get("permissions") != "read-only"
                or not isinstance(scope.get("tools"), list)
                or any(t not in ("read", "read_image", "find", "grep", "ls") for t in scope["tools"])
                or not header.get("child_profile") or not isinstance(call, list) or len(call) != 2
                or type(call[0]) is not int or call[0] < 1 or not isinstance(call[1], str)
                or not re.fullmatch("manual_[0-9a-f]{32}", call[1])):
            raise ValueError("只读组成员委派范围无效。")
        header["group_call"] = header["delegation_call"]

    state = AgentState(
        messages=[_logged_user_message(header["task"], header)], session_id=session_id,
    )
    pending = None
    return apply_records(session_id, (state, valid_end, header, pending), lines, records)


def apply_records(session_id, head, lines, records=None):
    state, valid_end, header, pending = head
    task = header["task"]
    for line in lines:
        if not line.endswith(b"\n"):
            break
        record = json.loads(line.decode("utf-8"))
        valid_end += len(line)
        if not isinstance(record, dict):
            raise ValueError("无效的会话记录。")
        if records is not None:
            records.append(record)
        keys = record.keys()
        if keys == {"delegation"}:
            apply_delegation(header, pending, len(state.messages), record["delegation"])
        elif keys == {"direct_delegation"}:
            state, pending = direct_request(state, header, pending, record["direct_delegation"])
        elif keys == {"delegation_group"}:
            state, pending = group_request(state, header, pending, record["delegation_group"])
        elif keys == {"delegation_group_stop"}:
            group_stop(header, pending, record["delegation_group_stop"])
        elif keys == {"name"}:
            header["name"] = validate_name(record["name"])
        elif keys == {"plan_mode"}:
            if type(record["plan_mode"]) is not bool or pending is not None:
                raise ValueError("规划模式切换无效")
            header["plan_mode"] = record["plan_mode"]
        elif keys == {"approval_choice"}:
            item = record["approval_choice"]
            if (not isinstance(item, dict) or set(item) not in ({"token", "shell", "choice", "binding_session", "workspace"},
                    {"token", "shell", "choice", "binding_session", "workspace", "execution_binding"})
                or item["choice"] not in ("approve", "reject", "cancel") or pending is not None):
                raise ValueError("审批决定记录无效。")
            if (not isinstance(item["binding_session"], str) or re.fullmatch(r"[0-9a-f]{32}", item["binding_session"]) is None
                or not isinstance(item["workspace"], str) or not Path(item["workspace"]).is_absolute()):
                raise ValueError("审批来源绑定无效。")
            request = approval_request(replace(state, session_id=item["binding_session"]), item["workspace"], item["shell"], check_policy=False, execution_binding=item.get("execution_binding"))
            if request["token"] != item["token"]:
                raise ValueError("审批请求已变化或标识不匹配。")
            if item["choice"] == "approve":
                pending = {"step": state.step, "tokens_in": state.tokens_in, "tokens_out": state.tokens_out,
                           "assistant": {"tool_calls": [request["call"]]}, "approval_token": item["token"],
                           "approval_request": request}
            elif item["choice"] == "reject":
                name = request["call"]["function"]["name"]
                action = "命令" if name == "bash" else "调用"
                state.messages.append({"role": "user", "content":
                    f"用户拒绝执行 {name} 请求 {request['call']['id']}。不要执行该{action}，请采用其他方案。"})
                state.stop_reason = ""
        elif keys == {"approval_result"}:
            item = record["approval_result"]
            if (not isinstance(item, dict) or set(item) != {"token", "content"}
                or pending is None or pending.get("approval_token") != item["token"]
                or not isinstance(item["content"], str)):
                raise ValueError("审批执行结果不匹配。")
            state.messages.extend(approved_messages(pending["approval_request"], item["content"]))
            if pending["approval_request"]["approval_contract"] == 4:
                server = pending["approval_request"]["call"]["function"]["name"].split("__", 2)[1]
                counts = header["mcp_calls"]
                counts[server] = counts.get(server, 0) + 1
            header["approved_nodes"].append(len(state.messages))
            state.stop_reason = ""
            pending = None
        elif keys == {"execution_metrics"}:
            header["execution_metrics"].append(check_execution(record["execution_metrics"]))
        elif keys == {"request_metrics"}:
            item = check_metrics(record["request_metrics"])
            header["request_metrics"].append(item)
            timeline = header["timeline"]
            if item["purpose"] == "main" and timeline and timeline[-1].get("pending_request"):
                timeline[-1].pop("pending_request")
                timeline[-1].update(item)
            else:
                timeline.append({"after_step": state.step, **item})
            if item["purpose"] == "main" and "request_info" in header:
                header["request_info_usage"] = item["usage"]
        elif keys - {"endpoint_id"} == {"model_selection"}:
            endpoint = record.get("endpoint_id")
            if endpoint is not None and (not isinstance(endpoint, str) or not re.fullmatch("[0-9a-f]{64}", endpoint)):
                raise ValueError("服务商端点记录无效。")
            if header.get("endpoint_id") and endpoint is None:
                raise ValueError("不能移除会话的端点绑定。")
            header["endpoint_id"] = endpoint
            model = record["model_selection"]
            profile = header.get("child_profile")
            if profile and (model != profile["model"] or endpoint != profile["endpoint"]):
                raise ValueError("子 Agent 已绑定模型和端点，不能切换。")
            if (not isinstance(model, str) or not model or any(c.isspace() for c in model)
                or pending is not None or state.stop_reason in PROTECTED_STOPS):
                raise ValueError("当前状态不允许模型切换或模型名称无效。")
            header["selected_model"] = model
        elif keys == {"request_info"}:
            item = check_request_info(record["request_info"], state, header, pending)
            header["timeline"].append({"step": item["step"], "purpose": "main", "pending_request": True,
                                       "message_count": item["message_count"], "input_estimate": item["input_estimate"],
                                       "context_trace": item.get("context_trace")})
            header["request_info"] = item
            header["request_info_usage"] = None
        elif keys == {"pending"}:
            if "draft_prompt" in header:
                raise ValueError("分支原文尚待编辑提交，禁止执行工具。")
            if header["version"] != 2:
                raise ValueError("旧版会话不支持工具执行前记录。")
            if pending is not None or state.finished:
                raise ValueError("工具执行前记录顺序无效。")
            pending = checked_pending(record["pending"], state)
        elif keys in ({"state"}, {"state", "base"}, {"state", "base", "delegation_call"}):
            if "draft_prompt" in header:
                raise ValueError("分支原文尚待编辑提交，禁止自动执行。")
            data = record["state"]
            if "base" in record:
                if header["version"] != 2:
                    raise ValueError("旧版会话不支持增量快照。")
                data = _expand_checkpoint(state, record)
            next_state = decode_state(data, task, session_id)
            if records is not None and "base" not in record:
                # 审批会追加消息，不能改写旧版完整快照中的原始列表。
                next_state.messages = next_state.messages.copy()
            added = _check_transition(state, next_state, header, pending)
            if "delegation_call" in record:
                check_turn_binding(header, state, added, record["delegation_call"])
                if "group_member" in header and header["delegation_turn"] == 1:
                    header["group_end"] = len(state.messages)
                header["delegation_call"] = record["delegation_call"]
                header["delegation_turn"] += 1
                header["delegation_start"] = len(state.messages)
            elif state.finished and added and "delegation_call" in header:
                # 手动 /open 后的独立追问不属于原父级调用。
                if "group_member" in header and header["delegation_call"] == header["group_call"]:
                    header["group_end"] = len(state.messages)
                header["delegation_call"] = None
            if next_state.turn_start_step != state.turn_start_step:
                header["mcp_calls"] = {}
            state, pending = next_state, None
            header.pop("navigation_pending", None)
        elif keys == {"navigation"}:
            if (record["navigation"] is not True or pending is not None
                or state.finished or state.stop_reason not in ("", "steered")
                or state.messages[-1]["role"] not in ("assistant", "tool")
                or header.get("navigation_pending")):
                raise ValueError("历史导航只能暂停在完整、安全的消息边界。")
            state.stop_reason = "steered"
            header["navigation_pending"] = True
        elif keys == {"fork_draft"}:
            if (
                record["fork_draft"] is not True or header["version"] != 2
                or "draft_prompt" in header or pending is not None
                or state.finished or state.stop_reason
                or state.messages[-1].get("role") != "user"
            ):
                raise ValueError("分支待编辑记录必须位于未执行的用户消息之后。")
            header["draft_prompt"] = display_user_message(state.messages[-1])
        elif keys in ({"fork_prompt"}, {"fork_prompt", "workspace_files"}):
            prompt = record["fork_prompt"]
            if "draft_prompt" not in header or not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("分支提交记录无效。")
            state = deepcopy(state)
            state.messages[-1] = _logged_user_message(prompt, record)
            first = next(m for m in state.messages if m["role"] == "user")
            task = first["content"]
            header["task"] = task
            if first.get("workspace_files"):
                header["workspace_files"] = True
            else:
                header.pop("workspace_files", None)
            header.pop("draft_prompt")
            _validate_state(state, task, session_id)
        elif keys == {"branch_summary_source"}:
            plan = record["branch_summary_source"]
            if pending is not None or not (state.finished or "draft_prompt" in header or header.get("navigation_pending")):
                raise ValueError("当前状态不能设置分支摘要来源。")
            if plan is not None:
                check_branch_source(plan)
            header["branch_summary_source"] = plan
            header.pop("branch_summary_result", None)
        elif keys in ({"branch_summary"}, {"branch_switch_summary"}):
            switching = "branch_switch_summary" in record
            item = _check_branch_summary(record["branch_switch_summary" if switching else "branch_summary"])
            if pending is not None or not (state.finished or "draft_prompt" in header or header.get("navigation_pending")):
                raise ValueError("当前状态不能保存分支摘要。")
            if switching:
                source = item["source"]["session_id"]
                if source == session_id:
                    raise ValueError("切换摘要不能引用自身。")
                if item["text"]:
                    header["branch_summaries"] = with_switch_summary(header["branch_summaries"], item)
            else:
                if header.get("branch_summary_result", {}).get("text"):
                    raise ValueError("当前分支摘要已经成功保存。")
                if header.get("branch_summary_source") != item["source"]:
                    raise ValueError("摘要来源与分叉记录不一致。")
                header["branch_summary_result"] = item
                if item["text"]:
                    header["branch_summaries"].append(item)
            state.tokens_in += item["tokens_in"]
            state.tokens_out += item["tokens_out"]
        else:
            raise ValueError("无效的会话记录。")
    return SessionSnapshot(state, valid_end, header, pending)


def validate_delegated_from(session_id: str, parent: str) -> None:
    if not isinstance(parent, str) or re.fullmatch(r"[0-9a-f]{32}", parent) is None or parent == session_id:
        raise ValueError("委派来源会话 ID 无效。")


def check_branch_source(source):
    if (
        not isinstance(source, dict) or set(source) != {"session_id", "start", "end", "sha256"}
        or not isinstance(source["session_id"], str) or re.fullmatch(r"[0-9a-f]{32}", source["session_id"]) is None
        or not isinstance(source["sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is None
        or type(source["start"]) is not int or type(source["end"]) is not int
        or not 0 <= source["start"] <= source["end"]
    ):
        raise ValueError("分支摘要内容无效。")


def _check_branch_summary(item: Any) -> dict[str, Any]:
    fields = {"source", "text", "error", "model", "tokens_in", "tokens_out", "usage_known"}
    if not isinstance(item, dict) or set(item) != fields:
        raise ValueError("分支摘要字段无效。")
    check_branch_source(item["source"])
    if (
        any(not isinstance(item[k], str) for k in ("text", "error", "model"))
        or bool(item["text"].strip()) == bool(item["error"])
        or any(type(item[k]) is not int or item[k] < 0 for k in ("tokens_in", "tokens_out"))
        or type(item["usage_known"]) is not bool
    ):
        raise ValueError("分支摘要内容无效。")
    return item


def with_switch_summary(summaries: list[dict], item: dict) -> list[dict]:
    """切换摘要覆盖同源非空区间时，旧正文退出候选和实际发送视图。"""
    source = item["source"]

    def covered(previous: dict) -> bool:
        old = previous["source"]
        return (old["session_id"] == source["session_id"]
                and source["start"] <= old["start"] < old["end"] <= source["end"])

    return [previous for previous in summaries if not covered(previous)] + [item]


def validate_name(name: str) -> str:
    if (
        not isinstance(name, str) or not name.strip() or len(name) > 80
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
    ):
        raise ValueError("会话名称须为 1 至 80 个字符的单行文本。")
    return name.strip()


def check_request_info(item: Any, state: AgentState, header: dict, pending: dict | None) -> dict[str, Any]:
    numbers = {"step", "input_estimate", "input_budget", "message_count"}
    optional = {"context_trace", "context_breakdown", "budget_sources", "output_token_reserve"}
    nullable_limits = {"max_steps", "max_output_tokens"}
    if (not isinstance(item, dict)
        or set(item) - optional != numbers | {"model"} | nullable_limits
        or not isinstance(item["model"], str) or not item["model"].strip()
        or len(item["model"]) > 256
        or any(type(item[k]) is not int or item[k] < 1 for k in numbers)):
        raise ValueError("请求诊断字段无效。")
    for field in nullable_limits:
        limit = item[field]
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError(f"请求诊断字段 {field} 无效。")
    budget_fields = set(BUDGET_FIELDS)
    if "output_token_reserve" in item:
        reserve = item["output_token_reserve"]
        if type(reserve) is not int or reserve < 1:
            raise ValueError("请求诊断字段 output_token_reserve 无效。")
        budget_fields.add("output_token_reserve")
    if "budget_sources" in item:
        sources = item["budget_sources"]
        if (not isinstance(sources, dict) or set(sources) != budget_fields
                or any(not isinstance(source, str) or not source.strip() for source in sources.values())):
            raise ValueError("请求预算来源无效。")
    if "context_trace" in item:
        check_context_trace(item["context_trace"])
    if "context_breakdown" in item:
        counts = item["context_breakdown"]
        if (not isinstance(counts, dict) or set(counts) != set(PROMPT_CATEGORIES)
            or any(type(value) is not int or value < 0 for value in counts.values())
            or sum(counts.values()) != item["input_estimate"]):
            raise ValueError("请求上下文估算明细无效。")
    if (pending is not None or state.finished or state.stop_reason or "draft_prompt" in header
        or header.get("navigation_pending") or item["step"] != state.step + 1):
        raise ValueError("请求诊断记录不在合法请求边界。")
    return item


def check_execution(item: Any) -> dict:
    if (not isinstance(item, dict)
        or set(item) != {"elapsed", "tokens_in", "tokens_out", "start_step", "end_step", "stop_reason"}
        or type(item["elapsed"]) not in (int, float) or not math.isfinite(item["elapsed"]) or item["elapsed"] < 0
        or any(type(item[k]) is not int or item[k] < 0 for k in ("tokens_in", "tokens_out", "start_step", "end_step"))
        or item["end_step"] < item["start_step"] or not isinstance(item["stop_reason"], str)):
        raise ValueError("执行片段指标无效。")
    return item


def check_metrics(item: Any) -> dict:
    if (not isinstance(item, dict) or set(item) - {"stream"} != {"model", "purpose", "elapsed", "outcome", "usage"}
        or item["purpose"] not in ("main", "summary", "branch_summary")
        or any(not isinstance(item[k], str) or not item[k] for k in ("model", "outcome"))
        or type(item["elapsed"]) not in (int, float) or not math.isfinite(item["elapsed"]) or item["elapsed"] < 0):
        raise ValueError("请求指标无效。")
    if "stream" in item:
        trace = item["stream"]
        if (not isinstance(trace, dict) or set(trace) != {"chunks", "first", "last", "phase", "errors"}
            or type(trace["chunks"]) is not int or trace["chunks"] < 0
            or trace["phase"] not in ("before", "other", "text", "reasoning", "tool")
            or not isinstance(trace["errors"], list) or len(trace["errors"]) > 6
            or any(not isinstance(name, str) or len(name) > 128 for name in trace["errors"])
            or (not trace["chunks"] and (trace["first"] is not None or trace["last"] is not None))
            or (trace["chunks"] and (any(type(trace[k]) not in (float, int) for k in ("first", "last"))
                                     or not 0 <= trace["first"] <= trace["last"] <= item["elapsed"]))):
            raise ValueError("分片指标无效。")
    usage = item["usage"]
    if usage is not None:
        names = {"prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens"}
        if (not isinstance(usage, dict) or set(usage) != names
            or any((v is None and k in {"prompt_tokens", "completion_tokens"})
                   or (v is not None and (type(v) is not int or v < 0)) for k, v in usage.items())
            or sum(usage[k] or 0 for k in ("cache_read_tokens", "cache_write_tokens")) > usage["prompt_tokens"]):
            raise ValueError("请求用量无效。")
    return item


def checkpoint(session_id: str, head: SessionSnapshot, state: AgentState, *, delegation_call=None) -> dict:
    """根据已验证的前一状态产生完整或增量快照，供两种存储共用。"""
    old, _, header, pending = head
    if "draft_prompt" in header:
        raise ValueError("分支原文尚待编辑提交，禁止自动执行。")
    checked = _validate_state(state, header["task"], session_id)
    added = _check_transition(old, checked, header, pending)
    if header["version"] == 1:
        return {"state": snapshot_fields(checked)}
    action_base = min(len(old.recent_actions), len(checked.recent_actions))
    if old.recent_actions[:action_base] != checked.recent_actions[:action_base]:
        action_base = 0
    changes = {name: getattr(checked, name) for name in _STATE_FIELDS
               if name not in {"messages", "recent_actions", "session_id"}
               and getattr(checked, name) != getattr(old, name)}
    changes.update(messages=added, recent_actions=checked.recent_actions[action_base:])
    record = {"base": [len(old.messages), action_base], "state": changes}
    if delegation_call is not None:
        check_turn_binding(header, old, added, delegation_call)
        record["delegation_call"] = delegation_call
    return record
