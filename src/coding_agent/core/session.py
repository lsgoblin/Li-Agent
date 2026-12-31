"""完整快照、工具执行前日志与进程锁。"""

from __future__ import annotations

from dataclasses import asdict, fields, replace
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
import json
import hashlib
from copy import deepcopy
import os
from pathlib import Path
import re
import math
import stat
import time
from typing import Any, NamedTuple
from uuid import uuid4

from agent_core.state import AgentState, PROTECTED_STOPS
from coding_agent.config import BUDGET_FIELDS

from .context import PROMPT_CATEGORIES, group_messages, shorten_latest_tool_results
from .diagnostics import check_context_trace, tool_evidence
from .delegation_log import (
    apply_delegation, check_turn_binding, direct_request, group_delivery, group_request, group_stop, validate_profile,
)
from .disk import exclusive_file_lock, open_for_archive_purge, staged_write
from .export import redact, render_html
from .approval import StaleApprovalError, approval_request, approved_messages
from .images import validate_image_records, validate_tool_images
from .skill_message import display_text, display_user_message


def _jsonl(records) -> bytes:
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


class SessionStore:
    def __init__(self, root: str | Path = ".agent-sessions") -> None:
        self.root = Path(root).resolve()
        self._write_heads = {}

    def _path(self, session_id: str) -> Path:
        if (
            not isinstance(session_id, str)
            or re.fullmatch(r"[0-9a-f]{32}", session_id) is None
        ):
            raise ValueError("无效的 session_id。")
        path = self.root / f"{session_id}.jsonl"
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("会话路径超出存储目录。")
        return path

    @staticmethod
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

    @staticmethod
    def _state(data: dict[str, Any], task: str, session_id: str) -> AgentState:
        names = {item.name for item in fields(AgentState)}
        if isinstance(data, dict):
            data = {"context_error": "", "summary_pending_until": 0, "summary_attempted_until": 0,
                    "summary_missing_usage": 0, "summary_stage": "", "prompt_sample": None, **data}
        # Day 3/4 快照缺少本轮起点，原单轮预算从累计第 0 步开始。
        if isinstance(data, dict) and set(data) == names - {"turn_start_step"}:
            data = {**data, "turn_start_step": 0}
        if not isinstance(data, dict) or set(data) != names:
            raise ValueError("会话快照字段不完整或不受支持。")
        return SessionStore._validate_state(AgentState(**data), task, session_id)

    @staticmethod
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

    @staticmethod
    def _expand_checkpoint(old: AgentState, record: dict[str, Any]) -> dict[str, Any]:
        base, changes = record["base"], record["state"]
        data = {field.name: getattr(old, field.name) for field in fields(AgentState)}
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

    def _check_transition(self, old: AgentState, new: AgentState, header: dict, pending: dict | None) -> list[dict]:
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
            expected.messages[-1] = SessionStore._logged_user_message(added[0]["content"], added[0])
            if new != expected:
                raise ValueError("追加用户消息时状态转换无效。")
        elif (
            new.turn_start_step != old.turn_start_step
            or (old.finished and not new.finished)
        ):
            raise ValueError("不能在恢复时重置本轮起点或完成状态。")
        if pending is not None:
            self._completes(old, new, pending)
            if "group_id" in pending and new != group_delivery(old, header, pending):
                raise UncertainSessionError("委派组快照与完整有序结果不匹配。")
        return added

    @staticmethod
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

    @staticmethod
    def _pending(data: Any, state: AgentState) -> dict[str, Any]:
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

    def _read_path(self, session_id: str, path: Path) -> SessionSnapshot:
        with path.open("rb") as file:
            return self._replay(session_id, file)

    def _open_log(self, session_id: str):
        return self._path(session_id).open("rb")

    def _read(self, session_id: str) -> SessionSnapshot:
        with self._open_log(session_id) as file:
            return self._replay(session_id, file)

    @staticmethod
    def _file_stamp(stat: os.stat_result) -> tuple[int, ...]:
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def _write_head(self, session_id: str):
        if session_id not in self._write_heads:
            return self._read(session_id)
        path = self._path(session_id)
        stamp = self._file_stamp(path.stat())
        cached = self._write_heads[session_id]
        if cached is not None and cached[0] == stamp:
            return cached[1]
        self._write_heads[session_id] = None
        head = self._read(session_id)
        if self._file_stamp(path.stat()) != stamp:
            raise RuntimeError("读取期间会话日志已变化。")
        self._write_heads[session_id] = (stamp, head)
        return head

    def _parse(self, session_id: str, data: bytes) -> SessionSnapshot:
        return self._replay(session_id, BytesIO(data))

    def _replay(self, session_id, lines, records=None):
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
            self._validate_delegated_from(session_id, header["delegated_from"])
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
            messages=[self._logged_user_message(header["task"], header)], session_id=session_id,
        )
        pending = None
        return self._apply_records(session_id, (state, valid_end, header, pending), lines, records)

    def _apply_records(self, session_id, head, lines, records=None):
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
                header["name"] = self._validate_name(record["name"])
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
                header["execution_metrics"].append(self._check_execution(record["execution_metrics"]))
            elif keys == {"request_metrics"}:
                item = self._check_metrics(record["request_metrics"])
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
                item = self._check_request_info(record["request_info"], state, header, pending)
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
                pending = self._pending(record["pending"], state)
            elif keys in ({"state"}, {"state", "base"}, {"state", "base", "delegation_call"}):
                if "draft_prompt" in header:
                    raise ValueError("分支原文尚待编辑提交，禁止自动执行。")
                data = record["state"]
                if "base" in record:
                    if header["version"] != 2:
                        raise ValueError("旧版会话不支持增量快照。")
                    data = self._expand_checkpoint(state, record)
                next_state = self._state(data, task, session_id)
                if records is not None and "base" not in record:
                    # 审批会追加消息，不能改写旧版完整快照中的原始列表。
                    next_state.messages = next_state.messages.copy()
                added = self._check_transition(state, next_state, header, pending)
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
                state.messages[-1] = self._logged_user_message(prompt, record)
                first = next(m for m in state.messages if m["role"] == "user")
                task = first["content"]
                header["task"] = task
                if first.get("workspace_files"):
                    header["workspace_files"] = True
                else:
                    header.pop("workspace_files", None)
                header.pop("draft_prompt")
                self._state(asdict(state), task, session_id)
            elif keys == {"branch_summary_source"}:
                plan = record["branch_summary_source"]
                if pending is not None or not (state.finished or "draft_prompt" in header or header.get("navigation_pending")):
                    raise ValueError("当前状态不能设置分支摘要来源。")
                if plan is not None:
                    self._check_branch_source(plan)
                header["branch_summary_source"] = plan
                header.pop("branch_summary_result", None)
            elif keys in ({"branch_summary"}, {"branch_switch_summary"}):
                switching = "branch_switch_summary" in record
                item = self._check_branch_summary(record["branch_switch_summary" if switching else "branch_summary"])
                if pending is not None or not (state.finished or "draft_prompt" in header or header.get("navigation_pending")):
                    raise ValueError("当前状态不能保存分支摘要。")
                if switching:
                    source = item["source"]["session_id"]
                    if source == session_id:
                        raise ValueError("切换摘要不能引用自身。")
                    if item["text"]:
                        header["branch_summaries"] = self.with_switch_summary(header["branch_summaries"], item)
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

    def new_session(
        self, task: str, *, workspace: str | Path | None = None,
        workspace_files: bool = False, images: list[dict[str, Any]] | None = None,
        initial_model: str | None = None, delegated_from: str | None = None, preset=None, plan_mode=False, endpoint_id=None,
        delegation_scope=None, delegation_call=None, child_profile=None, group_member=None,
    ) -> str:
        session_id = uuid4().hex
        if not isinstance(task, str) or not task.strip():
            raise ValueError("task 必须是非空字符串。")
        header = {"version": 2, "session_id": session_id, "task": task}
        if type(plan_mode) is not bool:
            raise ValueError("规划模式无效")
        if plan_mode:
            header["plan_mode"] = True
        if preset is not None:
            header["preset"] = preset
        if workspace_files:
            header["workspace_files"] = True
        if images:
            validate_image_records(images)
            header["images"] = images
        if workspace is not None:
            header["workspace"] = str(Path(workspace).resolve())
        if delegated_from is not None:
            SessionStore._validate_delegated_from(session_id, delegated_from)
            header["delegated_from"] = delegated_from
            if child_profile is not None:
                validate_profile(child_profile)
                header["child_profile"] = child_profile
            if delegation_call is not None:
                header["delegation_call"] = delegation_call
            if group_member is not None:
                header["group_member"] = group_member
            if delegation_scope is not None:
                header["delegation_scope"] = delegation_scope
        if endpoint_id is not None and initial_model is None:
            header["initial_endpoint"] = endpoint_id
        records = [header]
        if initial_model is not None:
            if not isinstance(initial_model, str) or not initial_model or any(c.isspace() for c in initial_model):
                raise ValueError("模型名称无效。")
            records.append({"model_selection": initial_model, **({"endpoint_id": endpoint_id} if endpoint_id else {})})
        data = _jsonl(records)
        if initial_model is not None or delegated_from is not None:
            self._publish(session_id, data)
        else:
            self._create(session_id, data)
        return session_id

    def _create(self, session_id, data):
        self.root.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(self._path(session_id), flags, 0o600), "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())

    @staticmethod
    def _validate_delegated_from(session_id: str, parent: str) -> None:
        if not isinstance(parent, str) or re.fullmatch(r"[0-9a-f]{32}", parent) is None or parent == session_id:
            raise ValueError("委派来源会话 ID 无效。")

    def begin_direct(self, session_id, child, task, call_id, turn, *, profile=None):
        state, end, header, pending = self._write_head(session_id)
        entry = {"child_session_id": child, "task": task, "call_id": call_id, "turn": turn}
        if profile is not None:
            entry["profile"] = profile
        check = {**header, "delegations": header["delegations"].copy(),
                 "delegation_history": header["delegation_history"].copy()}
        _, batch = direct_request(state, check, pending, entry)
        self._append_record(session_id, end, {"direct_delegation": entry})
        return batch["step"]

    def begin_group(self, session_id, group_id, step, items):
        state, end, header, pending = self._write_head(session_id)
        entry = {"version": 1, "group_id": group_id, "step": step, "items": items}
        check = {**header, "delegations": header["delegations"].copy(),
                 "delegation_groups": header["delegation_groups"].copy()}
        group_request(state, check, pending, entry)
        self._append_record(session_id, end, {"delegation_group": entry})

    def stop_group(self, session_id, group_id, reason):
        _, end, header, pending = self._write_head(session_id)
        entry = {"group_id": group_id, "reason": reason}
        check = {**header, "delegations": {k: v.copy() for k, v in header["delegations"].items()},
                 "delegation_groups": {k: v.copy() for k, v in header["delegation_groups"].items()}}
        group_stop(check, pending, entry)
        self._append_record(session_id, end, {"delegation_group_stop": entry})

    def record_delegation(self, session_id, child, **fields):
        state, end, header, pending = self._write_head(session_id)
        if "result" in fields or "hidden" in fields:
            previous = header["delegations"].get(child)
            if previous and previous["turn"] > 1:
                fields["turn"] = previous["turn"]
        entry = {"version": 2 if "turn" in fields else 1, "child_session_id": child, **fields}
        # 在副本上校验，持锁写缓存仅在 _append_record 中推进一次。
        check = {**header, "delegations": {k: v.copy() for k, v in header["delegations"].items()},
                 "delegation_history": header["delegation_history"].copy()}
        if apply_delegation(check, pending, len(state.messages), entry) is False:
            return
        self._append_record(session_id, end, {"delegation": entry})

    def append_step(self, session_id: str, state: AgentState, *, delegation_call=None) -> None:
        old, valid_end, header, pending = self._write_head(session_id)
        if "draft_prompt" in header:
            raise ValueError("分支原文尚待编辑提交，禁止自动执行。")
        checked = self._validate_state(state, header["task"], session_id)
        added = self._check_transition(old, checked, header, pending)
        if header["version"] == 1:
            self._append_record(session_id, valid_end, {"state": asdict(checked)})
            return
        action_base = min(len(old.recent_actions), len(checked.recent_actions))
        if old.recent_actions[:action_base] != checked.recent_actions[:action_base]:
            action_base = 0
        changes = {field.name: getattr(checked, field.name) for field in fields(AgentState)
                   if field.name not in {"messages", "recent_actions", "session_id"}
                   and getattr(checked, field.name) != getattr(old, field.name)}
        changes.update(messages=added, recent_actions=checked.recent_actions[action_base:])
        record = {"base": [len(old.messages), action_base], "state": changes}
        if delegation_call is not None:
            check_turn_binding(header, old, added, delegation_call)
            record["delegation_call"] = delegation_call
        self._append_record(session_id, valid_end, record)

    def _read_records(self, session_id: str):
        records = []
        with self._open_log(session_id) as file:
            head = self._replay(session_id, file, records)
        return head, records

    def _publish(self, session_id: str, content: bytes) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._path(session_id)
        with staged_write(target, content) as temporary:
            os.link(temporary, target)

    def _modified_ns(self, session_id: str) -> int:
        return self._path(session_id).stat().st_mtime_ns

    @staticmethod
    def _record_spans(records: list[dict[str, Any]]):
        """沿用原始记录序号，同时推导每条记录占用的历史消息区间。"""
        length = 1
        for index, record in enumerate(records[1:], start=1):
            start = length
            if "state" in record:
                size = len(record["state"]["messages"])
                length = length + size if "base" in record else size
            elif "direct_delegation" in record or "delegation_group" in record:
                length += 1
            elif "approval_result" in record:
                length += 3  # 批准生成的审计用户消息不会成为可编辑点。
            elif record.get("approval_choice", {}).get("choice") == "reject":
                length += 1
            yield index, record, start, length

    @staticmethod
    def _completed_turns(records: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        turns = {}
        number = 1
        finished, step = False, 0
        for index, record, _, length in SessionStore._record_spans(records):
            state = record.get("state")
            if "direct_delegation" in record or "delegation_group" in record:
                number += 1
                finished = False
                continue
            if state is None:
                if finished and number in turns and ("branch_summary" in record or "branch_switch_summary" in record):
                    turns[number]["record_index"] = index
                continue
            next_finished = state.get("finished", finished)
            step = state.get("step", step)
            if finished and not next_finished:
                number += 1
            finished = next_finished
            if not finished:
                continue
            task = next(m for m in reversed(messages[:length]) if m["role"] == "user")
            turns[number] = {
                "turn": number, "step": step, "record_index": index,
                "task": " ".join(display_user_message(task).split())[:120],
            }
        return list(turns.values())

    def history(self, session_id: str) -> list[dict[str, Any]]:
        with self.claim(session_id):
            head, records = self._read_records(session_id)
            return self._completed_turns(records, head.state.messages)

    @staticmethod
    def _user_points(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        header = records[0]
        points = [{"message": 1, "text": header["task"],
                   "display": display_text(header["task"], workspace_files=header.get("workspace_files") is True),
                   "record_index": 0}]
        for index, record, start, end in SessionStore._record_spans(records):
            if "state" in record:
                messages = record["state"]["messages"]
                added = messages if "base" in record else messages[start:end]
                for position, message in enumerate(added, start=start + 1):
                    if message["role"] == "user":
                        content = message["content"]
                        points.append({"message": position, "text": content, "display": display_user_message(message),
                                       "record_index": index})
            elif "fork_prompt" in record:
                content = record["fork_prompt"]
                points[-1].update(text=content, record_index=index,
                                  display=display_text(content, workspace_files=record.get("workspace_files") is True))
        return points

    def user_history(self, session_id: str) -> list[dict[str, Any]]:
        """消息编号是完整历史中的位置，工具结果也占位置。"""
        with self.claim(session_id):
            _, records = self._read_records(session_id)
            return self._user_points(records)

    @staticmethod
    def _message_nodes(records: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        users = {p["message"]: p["record_index"] for p in SessionStore._user_points(records)}
        boundaries = {}
        safe = False
        reason = ""
        for index, record, _, length in SessionStore._record_spans(records):
            if "state" in record:
                reason = record["state"].get("stop_reason", reason)
                safe = reason in ("", "steered", "done") and messages[length - 1]["role"] != "user"
                if safe:
                    boundaries[length] = index
            elif "pending" in record or "direct_delegation" in record or "delegation_group" in record:
                safe = False
            elif "approval_choice" in record:
                if record["approval_choice"]["choice"] == "reject":
                    reason = ""
                safe = False
            elif "approval_result" in record:
                reason = ""
                boundaries[length] = index
                safe = True
            elif safe and any(key in record for key in ("branch_summary", "branch_switch_summary", "navigation")):
                boundaries[length] = index
            if "navigation" in record:
                reason = "steered"
        return [{"node": i, "role": m["role"],
                 "text": display_user_message(m) if m["role"] == "user"
                         else m.get("content") or json.dumps(m.get("tool_calls", []), ensure_ascii=False),
                 "mode": "edit" if i in users else "continue" if i in boundaries else "blocked",
                 "record_index": users.get(i, boundaries.get(i))}
                for i, m in enumerate(messages, start=1)]

    def message_nodes(self, session_id: str) -> list[dict[str, Any]]:
        with self.claim(session_id):
            head, records = self._read_records(session_id)
            return self._message_nodes(records, head.state.messages)

    def navigation_pending(self, session_id: str) -> bool:
        return bool(self._read(session_id)[2].get("navigation_pending"))

    def draft_prompt(self, session_id: str) -> str | None:
        return self._read(session_id)[2].get("draft_prompt")

    def submit_draft(self, session_id: str, prompt: str, *, workspace_files: bool = False) -> AgentState:
        """调用方持有会话锁；编辑只替换尚未执行的分支原文。"""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt 必须是非空字符串。")
        _, valid_end, header, _ = self._read(session_id)
        if "draft_prompt" not in header:
            raise ValueError("当前会话没有待提交的分支原文。")
        record = {"fork_prompt": prompt}
        if workspace_files:
            record["workspace_files"] = True
        self._append_record(session_id, valid_end, record)
        return self.load(session_id)

    @staticmethod
    def _check_branch_source(source):
        if (
            not isinstance(source, dict) or set(source) != {"session_id", "start", "end", "sha256"}
            or not isinstance(source["session_id"], str) or re.fullmatch(r"[0-9a-f]{32}", source["session_id"]) is None
            or not isinstance(source["sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is None
            or type(source["start"]) is not int or type(source["end"]) is not int
            or not 0 <= source["start"] <= source["end"]
        ):
            raise ValueError("分支摘要内容无效。")

    @staticmethod
    def _check_branch_summary(item: Any) -> dict[str, Any]:
        fields = {"source", "text", "error", "model", "tokens_in", "tokens_out", "usage_known"}
        if not isinstance(item, dict) or set(item) != fields:
            raise ValueError("分支摘要字段无效。")
        SessionStore._check_branch_source(item["source"])
        if (
            any(not isinstance(item[k], str) for k in ("text", "error", "model"))
            or bool(item["text"].strip()) == bool(item["error"])
            or any(type(item[k]) is not int or item[k] < 0 for k in ("tokens_in", "tokens_out"))
            or type(item["usage_known"]) is not bool
        ):
            raise ValueError("分支摘要内容无效。")
        return item

    @staticmethod
    def _messages_hash(messages: list[dict[str, Any]]) -> str:
        return hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    @staticmethod
    def with_switch_summary(summaries: list[dict], item: dict) -> list[dict]:
        """切换摘要覆盖同源非空区间时，旧正文退出候选和实际发送视图。"""
        source = item["source"]

        def covered(previous: dict) -> bool:
            old = previous["source"]
            return (old["session_id"] == source["session_id"]
                    and source["start"] <= old["start"] < old["end"] <= source["end"])

        return [previous for previous in summaries if not covered(previous)] + [item]

    def branch_info(self, session_id: str) -> dict[str, Any]:
        return self.snapshot(session_id).branch_info()

    def switch_summary_source(self, source_id: str, target_id: str, target_messages: list[dict]) -> tuple[dict, list[dict]]:
        """在源锁内读取；只返回共同完整消息组之后的离开分支历史。"""
        if source_id == target_id:
            raise ValueError("切换摘要不能引用自身。")
        target = self.snapshot(target_id)
        destination = target.header.get("workspace")
        with self.claim(source_id):
            source = self.snapshot(source_id)
            if source.header.get("endpoint_id") != target.header.get("endpoint_id"):
                raise ValueError("跨端点分支摘要已阻止，请先在源会话和目标会话确认相同服务商。")
            state = source.load()
            origin = source.header.get("workspace")
            if not origin or not destination or Path(origin).resolve() != Path(destination).resolve():
                raise ValueError("只能在同一工作区携带离开分支摘要。")
            start = 0
            for group in group_messages(state.messages):
                end = start + len(group)
                if target_messages[start:end] != group:
                    break
                start = end
            plan = {"session_id": source_id, "start": start, "end": len(state.messages),
                    "sha256": self._messages_hash(state.messages)}
            return plan, state.messages[start:]

    def branch_source(self, session_id: str) -> list[dict[str, Any]]:
        """调用方持有目标锁；仅在源锁内读取冻结的消息前缀。"""
        target = self.snapshot(session_id)
        info = target.branch_info()
        plan = info["source"]
        if not plan or (info["result"] and info["result"]["text"]):
            raise ValueError("当前会话没有待生成的分支摘要。")
        # 同时校验来源字段，避免导入的元数据影响路径或范围。
        self._check_branch_source(plan)
        if plan["session_id"] == session_id:
            raise ValueError("分支摘要不能引用自身。")
        with self.claim(plan["session_id"]):
            source = self.snapshot(plan["session_id"])
            if source.header.get("endpoint_id") != target.header.get("endpoint_id"):
                raise ValueError("跨端点分支摘要已阻止，请先在源会话和目标会话确认相同服务商。")
            state = source.load()
            messages = state.messages[:plan["end"]]
            if len(messages) != plan["end"] or self._messages_hash(messages) != plan["sha256"]:
                raise ValueError("源分支历史与分叉时不一致，禁止生成摘要。")
            suffix = messages[plan["start"]:]
            group_messages(suffix)
            # 更早分叉携带、但未保留在目标前缀中的摘要也属于离开分支的数据。
            lost = [item for item in source.header["branch_summaries"]
                    if item not in info["summaries"]]
            if lost:
                suffix = [{"role": "user", "content": "源分支此前携带的历史摘要数据：\n" +
                           json.dumps(lost, ensure_ascii=False)}, *suffix]
            return suffix

    def save_branch_summary(self, session_id: str, item: dict[str, Any], *, switching: bool = False) -> None:
        """调用方持有目标锁；先回放校验，再追加完整结果。"""
        head = self._read(session_id)
        record = {"branch_switch_summary" if switching else "branch_summary": item}
        self._apply_records(session_id, head, (_jsonl([record]),))
        self._append_record(session_id, head.valid_end, record)

    def fork(self, session_id: str, *, turn: int | None = None, message: int | None = None,
             summary: bool = False, node: int | None = None) -> str:
        """复制已完成会话的完整记录，发布为独立会话。"""
        if turn is not None and (type(turn) is not int or turn < 1):
            raise ValueError("turn 必须是从 1 开始的整数。")
        if message is not None and (type(message) is not int or message < 1 or turn is not None):
            raise ValueError("message 必须是从 1 开始的整数，且不能与 turn 同时指定。")
        if type(summary) is not bool:
            raise ValueError("summary 必须是布尔值。")
        if node is not None and (type(node) is not int or node < 1 or message is not None or turn is not None):
            raise ValueError("node 必须是正整数，且不能与 message 或 turn 同用。")
        with self.claim(session_id):
            (state, _, header, pending), records = self._read_records(session_id)
            if pending is not None:
                raise UncertainSessionError("工具状态未确认，禁止分叉；请先人工核对。")
            if not state.finished:
                raise ValueError(f"会话尚未完成（{state.stop_reason or 'ready'}），请用 resume 恢复适用的会话。")
            workspace = header.get("workspace")
            if workspace is None or not Path(workspace).is_dir():
                raise ValueError("会话缺少有效工作区绑定。")

            new_id = uuid4().hex
            for key in ("parent_node", "parent_message", "parent_turn"):
                records[0].pop(key, None)
            selected_node = None
            if node is not None:
                selected_node = next((p for p in self._message_nodes(records, state.messages) if p["node"] == node), None)
                if selected_node is None or selected_node["mode"] == "blocked":
                    raise ValueError("该节点不可选择；工具批次必须完整保留，请查看 history --all。")
                if selected_node["mode"] == "edit":
                    message = node
            if message is not None:
                point = selected_node or next((p for p in self._user_points(records) if p["message"] == message), None)
                if point is None:
                    raise ValueError("找不到该用户消息，请先查看 history --messages。")
                records = records[:point["record_index"] + 1]
                records.append({"fork_draft": True})
                records[0].update(parent_message=message)
            elif selected_node is not None:
                records = records[:selected_node["record_index"] + 1]
                prefix, _, selected_header, _ = self._parse(session_id, _jsonl(records))
                if not prefix.finished and not selected_header.get("navigation_pending"):
                    records.append({"navigation": True})
            else:
                turns = self._completed_turns(records, state.messages)
                selected = turns[-1] if turn is None else next((item for item in turns if item["turn"] == turn), None)
                if selected is None:
                    raise ValueError(f"找不到已完成的第 {turn} 轮，请先查看 history。")
                if turn is not None:
                    records = records[:selected["record_index"] + 1]
                records[0].update(parent_turn=selected["turn"])
            if (message is not None or node is not None or turn is not None) and "name" in header:
                records.append({"name": header["name"]})
            if node is not None:
                records[0]["parent_node"] = node
            if summary:
                # 快照只能追加消息。待编辑的用户消息也属于离开分支。
                end = len(state.messages)
                start = message - 1 if message is not None else max(
                    (length for _, _, _, length in self._record_spans(records)), default=1
                )
                records.append({"branch_summary_source": {
                    "session_id": session_id, "start": start, "end": end,
                    "sha256": self._messages_hash(state.messages),
                }})
            elif header.get("branch_summary_source"):
                records.append({"branch_summary_source": None})
            if header.get("plan_mode") and not next(
                (record["plan_mode"] for record in reversed(records) if "plan_mode" in record), False
            ):
                records.append({"plan_mode": True})
            records[0]["parent_session_id"] = session_id
            records[0].pop("imported_from_session_id", None)
            self._publish(new_id, self._copy_log(new_id, records))
            return new_id

    def _copy_log(self, new_id, records):
        """重绑定头记录和旧版完整快照，发布前按新 ID 回放校验。"""
        records[0]["session_id"] = new_id
        for record in records[1:]:
            if "state" in record and "base" not in record:
                record["state"]["session_id"] = new_id
        data = _jsonl(records)
        self._parse(new_id, data)
        return data

    def render_export_html(self, session_id: str, *, secrets: tuple[str, ...] = ()) -> str:
        """从会话快照渲染脱敏导出，仅读取原记录。"""
        state, _, header, pending = self._read(session_id)
        return render_html(*redact([header, asdict(state), pending], secrets))

    def export(self, session_id: str, output: str | Path, *, secrets: tuple[str, ...] = ()) -> Path:
        target = Path(output).resolve()
        suffix = target.suffix.lower()
        if suffix not in {".html", ".jsonl"}:
            raise ValueError("导出文件须使用 .html 或 .jsonl 扩展名。")
        if target.is_relative_to(self.root):
            raise ValueError("请选择会话存储目录之外的导出位置。")
        with self.claim(session_id):
            if suffix == ".jsonl":
                _, records = self._read_records(session_id)
                content = _jsonl(redact(records, secrets))
            else:
                content = self.render_export_html(session_id, secrets=secrets).encode("utf-8")
            with staged_write(target, content) as temporary:
                os.link(temporary, target)
        return target

    def import_session(
        self, source: str | Path, *, workspace: str | Path | None = None,
        secrets: tuple[str, ...] = (),
    ) -> str:
        path = Path(source).resolve(strict=True)
        if path.suffix.lower() != ".jsonl" or not path.is_file():
            raise ValueError("请选择 JSONL 会话文件。")
        with path.open("rb") as file:
            data = file.read(32 * 1024 * 1024 + 1)
        if len(data) > 32 * 1024 * 1024:
            raise ValueError("导入文件超过 32 MiB 上限。")
        if not data.endswith(b"\n"):
            raise ValueError("导入日志末尾不完整，请使用完整的 JSONL 文件。")
        try:
            data = data.decode("utf-8-sig").encode("utf-8")
            records = [json.loads(line) for line in data.splitlines()]
            original_id = records[0]["session_id"]
            self._path(original_id)
            self._parse(original_id, data)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ValueError(f"导入日志结构无效（{type(exc).__name__}）。") from exc

        if workspace is not None:
            directory = Path(workspace).resolve(strict=True)
            if not directory.is_dir():
                raise ValueError("导入工作区必须是目录。")
            records[0]["workspace"] = str(directory)
        new_id = uuid4().hex
        records = redact(records, secrets)
        records[0]["imported_from_session_id"] = original_id
        try:
            content = self._copy_log(new_id, records)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ValueError("脱敏后的日志结构无效，导入已停止。") from exc
        self._publish(new_id, content)
        return new_id

    def begin_tools(self, session_id: str, state: AgentState) -> None:
        old, valid_end, header, pending = self._write_head(session_id)
        if "draft_prompt" in header:
            raise ValueError("分支原文尚待编辑提交，禁止执行工具。")
        if header.get("navigation_pending"):
            raise ValueError("历史节点等待新的继续要求，禁止执行工具。")
        if header["version"] != 2:
            raise ValueError("旧版会话仅支持快照读取，不支持自动工具恢复。")
        if old.finished:
            raise ValueError("已完成的会话不能开始新的工具批次。")
        if pending is not None:
            raise UncertainSessionError("上一批工具状态不确定，禁止自动执行。")
        if not state.messages or state.messages[:-1] != old.messages:
            raise ValueError("工具执行前历史与上次快照不一致。")
        data = self._pending({
            "step": state.step, "assistant": state.messages[-1],
            "tokens_in": state.tokens_in, "tokens_out": state.tokens_out,
        }, old)
        self._append_record(session_id, valid_end, {"pending": data})

    def _append_record(self, session_id: str, valid_end: int, record: dict[str, Any]) -> None:
        data = _jsonl([record])
        # 缓存仅在持锁追加时使用；出错后下一次操作以磁盘记录为准。
        path = self._path(session_id)
        cached = self._write_heads.get(session_id)
        if cached is not None:
            self._write_heads[session_id] = None
            stamp, head = cached
            if valid_end != head[1] or self._file_stamp(path.stat()) != stamp:
                raise RuntimeError("追加前会话日志已变化。")
            next_head = self._apply_records(session_id, head, (data,))
        with path.open("r+b") as file:
            file.seek(valid_end)
            if os.fstat(file.fileno()).st_size != valid_end:
                file.truncate()
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if cached is not None:
            new_stamp = self._file_stamp(path.stat())
            if new_stamp[:2] == stamp[:2] and new_stamp[2] == next_head[1]:
                self._write_heads[session_id] = (new_stamp, next_head)

    def snapshot(self, session_id: str) -> SessionSnapshot:
        return self._read(session_id)

    def load(self, session_id: str, *, allow_pending: bool = False) -> AgentState:
        return self.snapshot(session_id).load(allow_pending=allow_pending)

    def workspace(self, session_id: str) -> str | None:
        return self._read(session_id)[2].get("workspace")

    def delegated_from(self, session_id: str) -> str | None:
        return self._read(session_id)[2].get("delegated_from")

    def delegation_candidates(self, parent: str):
        """旧日志只有单向关联。先查首行，避免为列任务回放其他会话的完整历史。"""
        for sid in self.list_sessions():
            try:
                with self._open_log(sid) as stream:
                    header = json.loads(stream.readline())
                if isinstance(header, dict) and header.get("delegated_from") == parent:
                    yield sid
            except (OSError, ValueError, RuntimeError):
                continue

    @staticmethod
    def _validate_name(name: str) -> str:
        if (
            not isinstance(name, str) or not name.strip() or len(name) > 80
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
        ):
            raise ValueError("会话名称须为 1 至 80 个字符的单行文本。")
        return name.strip()

    def set_name(self, session_id: str, name: str) -> None:
        name = self._validate_name(name)
        with self.claim(session_id):
            _, valid_end, _, _ = self._read(session_id)
            self._append_record(session_id, valid_end, {"name": name})

    @staticmethod
    def _status(state, header, pending):
        if pending:
            return "interrupted_tools"
        if "draft_prompt" in header:
            return "fork_draft"
        return "navigation" if header.get("navigation_pending") else state.stop_reason or "ready"

    def describe(self, session_id: str, *, archived: bool = False) -> dict[str, Any]:
        if archived:
            path = self._archived_path(session_id)
            info = self._plain_stat(path)
            state, _, header, pending = self._read_path(session_id, path)
            modified_ns = info.st_mtime_ns
        else:
            state, _, header, pending = self._read(session_id)
            modified_ns = self._modified_ns(session_id)
        return {
            "session_id": session_id,
            "name": header.get("name") or " ".join(header["task"].split())[:80],
            "workspace": header.get("workspace"),
            "parent_session_id": header.get("parent_session_id") or header.get("delegated_from"),
            "delegated_from": header.get("delegated_from"),
            "parent_turn": header.get("parent_turn"),
            "parent_message": header.get("parent_message"),
            "parent_node": header.get("parent_node"),
            "imported_from_session_id": header.get("imported_from_session_id"),
            "step": state.step,
            "stop_reason": self._status(state, header, pending),
            "modified_ns": modified_ns,
        }

    @staticmethod
    def _check_request_info(item: Any, state: AgentState, header: dict, pending: dict | None) -> dict[str, Any]:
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

    def record_request(self, session_id: str, item: dict[str, Any]) -> None:
        """调用方持有会话锁；保存请求尝试信息，不保存提示或凭据。"""
        state, valid_end, header, pending = self._write_head(session_id)
        self._check_request_info(item, state, header, pending)
        self._append_record(session_id, valid_end, {"request_info": item})

    def plan_mode(self, session_id: str) -> bool:
        return self._read(session_id)[2].get("plan_mode", False)

    def set_plan_mode(self, session_id: str, enabled: bool) -> None:
        with self.claim(session_id):
            state, end, header, pending = self._read(session_id)
            if type(enabled) is not bool or pending or state.stop_reason in {"requires_approval", "interrupted_tools"}:
                raise ValueError("请先处理审批或未决工具，再切换规划模式")
            if enabled != header.get("plan_mode", False):
                self._append_record(session_id, end, {"plan_mode": enabled})

    def preset(self, session_id: str) -> dict | None:
        return self._read(session_id)[2].get("preset")

    def selection(self, session_id):
        header = self._read(session_id)[2]
        return header.get("selected_model"), header.get("endpoint_id")

    def selected_model(self, session_id: str) -> str | None:
        return self._read(session_id)[2].get("selected_model")

    @staticmethod
    def _check_execution(item: Any) -> dict:
        if (not isinstance(item, dict)
            or set(item) != {"elapsed", "tokens_in", "tokens_out", "start_step", "end_step", "stop_reason"}
            or type(item["elapsed"]) not in (int, float) or not math.isfinite(item["elapsed"]) or item["elapsed"] < 0
            or any(type(item[k]) is not int or item[k] < 0 for k in ("tokens_in", "tokens_out", "start_step", "end_step"))
            or item["end_step"] < item["start_step"] or not isinstance(item["stop_reason"], str)):
            raise ValueError("执行片段指标无效。")
        return item

    def record_execution(self, session_id: str, item: dict) -> None:
        self._check_execution(item)
        _, end, _, _ = self._write_head(session_id)
        self._append_record(session_id, end, {"execution_metrics": item})

    @staticmethod
    def _check_metrics(item: Any) -> dict:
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

    def record_metrics(self, session_id: str, item: dict) -> None:
        self._check_metrics(item)
        _, end, _, _ = self._write_head(session_id)
        self._append_record(session_id, end, {"request_metrics": item})

    def metrics(self, session_id: str) -> list[dict]:
        return self._read(session_id)[2]["request_metrics"]

    def last_request(self, session_id: str) -> dict | None:
        return self._read(session_id)[2].get("request_info")

    def chat_status(self, session_id: str):
        """从同一日志版本取得空闲输入区所需的状态。"""
        _, _, header, _ = self._read(session_id)
        return header.get("selected_model"), header.get("workspace"), header["request_metrics"], header.get("draft_prompt")

    def chat_snapshot(self, session_id: str):
        state, _, header, _ = self._read(session_id)
        return state, header.get("request_info"), header.get("request_info_usage")

    def select_model(self, session_id: str, model: str, endpoint_id=None) -> None:
        state, end, header, pending = self._read(session_id)
        if header.get("child_profile"):
            raise ValueError("子 Agent 已绑定模型和端点，不能切换。")
        if endpoint_id is None:
            endpoint_id = header.get("endpoint_id")
        if endpoint_id is not None and (not isinstance(endpoint_id, str) or not re.fullmatch("[0-9a-f]{64}", endpoint_id)):
            raise ValueError("模型端点摘要无效。")
        if pending is not None or state.stop_reason in PROTECTED_STOPS:
            raise ValueError("当前状态禁止切换模型；先处理审批或未决工具。")
        if not isinstance(model, str) or not model or any(c.isspace() for c in model):
            raise ValueError("模型名称无效。")
        self._append_record(session_id, end, {"model_selection": model, **({"endpoint_id": endpoint_id} if endpoint_id else {})})

    def approval(self, session_id: str, shell: str | None, *, execution_binding=None, check_policy=True) -> dict:
        state, _, header, pending = self._read(session_id)
        if pending is not None:
            raise UncertainSessionError("工具状态未确认，禁止审批或重放。")
        return approval_request(state, header.get("workspace"), shell, execution_binding=execution_binding,
                                check_policy=check_policy, allow_unbound=not check_policy)

    def choose_approval(self, session_id: str, token: str, shell: str | None, choice: str, *, execution_binding=None) -> dict:
        """调用方持有会话锁；批准日志刷盘完成后才允许执行。"""
        request = self.approval(session_id, shell, execution_binding=execution_binding)
        if choice not in ("approve", "reject", "cancel"):
            raise ValueError("审批标识已变化或决定无效，请重新查看请求。")
        if token != request["token"]:
            raise StaleApprovalError("审批标识已变化，请重新查看请求。")
        if choice == "approve":
            state = self.load(session_id)
            marker = next(m for m in reversed(state.messages) if m.get("approval_required"))
            created = marker.get("approval_created_ns")
            # Legacy requests predate the persisted creation timestamp.
            age = time.time_ns() - (created if created is not None else self._modified_ns(session_id))
            if not 0 <= age <= 900 * 10**9:
                raise StaleApprovalError("审批已过期或日志时间异常，请拒绝并重新请求。")
        _, end, _, _ = self._read(session_id)
        self._append_record(session_id, end, {"approval_choice": {"token": token, "shell": shell, "choice": choice,
                                                                 "binding_session": session_id, "workspace": request["workspace"],
                                                                 **({"execution_binding": execution_binding} if execution_binding is not None else {})}})
        return request

    def finish_approval(self, session_id: str, token: str, content: str) -> None:
        _, end, _, pending = self._read(session_id)
        if pending is None or pending.get("approval_token") != token or not isinstance(content, str):
            raise ValueError("审批执行结果不匹配。")
        self._append_record(session_id, end, {"approval_result": {"token": token, "content": content}})

    def diagnostics(self, session_id: str) -> dict[str, Any]:
        """只读取稳定日志；不请求模型、不重新压缩或试运行工具。"""
        with self.claim(session_id):
            state, _, header, pending = self._read(session_id)
            status = self._status(state, header, pending)
            workspace = header.get("workspace")
            valid_workspace = workspace is not None and Path(workspace).is_dir()
            messages = state.messages
            counts = {role: sum(m["role"] == role for m in messages) for role in ("user", "assistant", "tool")}
            image_total = sum(len(m.get("images") or ()) for m in messages)
            calls = sum(len(m.get("tool_calls") or []) for m in messages if m["role"] == "assistant")
            call_names = {c["id"]: c["function"]["name"] for m in messages for c in (m.get("tool_calls") or [])}
            failures = [{"node": i, "tool_call_id": m["tool_call_id"], "tool": call_names.get(m["tool_call_id"], "unknown")}
                        for i, m in enumerate(messages, 1) if m["role"] == "tool"
                        and isinstance(m.get("content"), str) and m["content"].startswith("工具执行失败：")]
            known_request = header.get("request_info")
            request = known_request if known_request and known_request["step"] <= state.step else None
            # 执行前日志可能比最新完整快照更靠后，计数分开显示。
            return {"session_id": session_id, "name": header.get("name") or " ".join(header["task"].split())[:80],
                    "workspace": workspace, "workspace_exists": valid_workspace, "version": header["version"],
                    "status": status, "step": state.step, "turn_start_step": state.turn_start_step,
                    "turn_steps": state.step - state.turn_start_step,
                    "tokens_in": state.tokens_in, "tokens_out": state.tokens_out,
                    "selected_model": header.get("selected_model"), "request_metrics": header["request_metrics"],
                    "execution_metrics": header["execution_metrics"],
                    "timeline": header["timeline"],
                    "tool_evidence": tool_evidence(messages, set(header["approved_nodes"])),
                    "messages": counts, "tool_calls": calls,
                    "image_count": image_total,
                    "tool_failure_markers": failures,
                    "request": request, "uncheckpointed_request": known_request if request is None else None,
                    "summary_until": state.summary_until, "has_summary": bool(state.summary),
                    "summary_error": state.summary_error, "context_error": state.context_error,
                    "summary_stage": state.summary_stage, "summary_pending_until": state.summary_pending_until,
                    "summary_attempted_until": state.summary_attempted_until,
                    "summary_missing_usage": state.summary_missing_usage,
                    "branch_summary_count": len(header["branch_summaries"]),
                    "branch_summary_error": header.get("branch_summary_result", {}).get("error", ""),
                    "pending": {"step": pending["step"], "tokens_in": pending["tokens_in"], "tokens_out": pending["tokens_out"],
                                "tools": [c["function"]["name"] for c in pending["assistant"]["tool_calls"]]} if pending else None,
                    "can_recover_context": valid_workspace and header["version"] == 2 and
                        status == "context_overflow" and bool(shorten_latest_tool_results(messages)),
                    "can_try_resume": valid_workspace and header["version"] == 2 and status not in
                        PROTECTED_STOPS | {"done", "fork_draft", "navigation", "context_overflow"}}

    def summaries(self, workspace: str | Path | None = None, *, archived: bool = False) -> list[dict[str, Any]]:
        root = Path(workspace).resolve() if workspace is not None else None
        result = []
        for session_id in (self.list_archived() if archived else self.list_sessions()):
            try:
                entry = self.describe(session_id, archived=archived)
                if root is not None and (
                    entry["workspace"] is None or Path(entry["workspace"]).resolve() != root
                ):
                    continue
            except (OSError, ValueError, RuntimeError):
                if root is None:
                    result.append({"session_id": session_id, "error": True, "modified_ns": 0})
                continue
            result.append(entry)
        return sorted(result, key=lambda entry: (entry["modified_ns"], entry["session_id"]), reverse=True)

    def pending(self, session_id: str) -> dict[str, Any] | None:
        return self._read(session_id)[3]

    @contextmanager
    def claim(self, session_id: str):
        path = self._path(session_id)
        if not path.is_file():
            raise FileNotFoundError(f"会话不存在：{session_id}")
        with exclusive_file_lock(self._lock_path(session_id), "会话正在另一个进程中运行。"):
            try:
                from ..plugin_runtime.storage import session_state
                self._write_heads[session_id] = None
                with session_state(self.root, session_id):
                    yield
            finally:
                self._write_heads.pop(session_id, None)

    def _lock_path(self, session_id: str) -> Path:
        self._path(session_id)
        lock_path = self.root / f"{session_id}.lock"
        if not lock_path.resolve().is_relative_to(self.root):
            raise ValueError("锁文件路径超出存储目录。")
        return lock_path

    @contextmanager
    def _locked(self, session_id: str):
        """归档/恢复/清理与 claim 共用同一会话锁，不需要活动文件存在。"""
        lock_path = self._lock_path(session_id)
        try:
            self._plain_stat(lock_path)
        except FileNotFoundError:
            if not self.root.is_dir():
                raise
        with exclusive_file_lock(lock_path, "会话正在另一个进程中运行。"):
            yield

    @staticmethod
    def _is_plain_stat(info: os.stat_result, *, directory: bool = False) -> bool:
        valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        return (valid_type
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and (directory or info.st_nlink == 1))

    def _plain_stat(self, path: Path, *, directory: bool = False) -> os.stat_result:
        info = path.lstat()
        if not self._is_plain_stat(info, directory=directory):
            raise ValueError("会话维护路径必须是普通目录或独立的普通文件。")
        return info

    def list_sessions(self) -> list[str]:
        return self._list_sessions(self.root)

    @staticmethod
    def _list_sessions(root: Path) -> list[str]:
        return sorted(
            path.stem for path in root.glob("*.jsonl")
            if path.is_file() and not path.is_symlink()
            and re.fullmatch(r"[0-9a-f]{32}", path.stem)
        )

    def _archive_root(self) -> Path:
        path = self.root / "archive"
        try:
            self._plain_stat(path, directory=True)
        except FileNotFoundError:
            pass
        return path

    def _archived_path(self, session_id: str) -> Path:
        return self._archive_root() / self._path(session_id).name

    def list_archived(self) -> list[str]:
        return self._list_sessions(self._archive_root())

    @staticmethod
    def _retention_cutoff(older_than_days: float, now: datetime | float | None = None) -> int:
        if type(older_than_days) not in (int, float) or not math.isfinite(older_than_days) or older_than_days < 0:
            raise ValueError("保留期必须是非负天数。")
        if now is None:
            now_seconds = time.time()
        elif isinstance(now, datetime):
            now_seconds = now.timestamp()
        elif type(now) in (int, float) and math.isfinite(now):
            now_seconds = float(now)
        else:
            raise ValueError("now 必须是时间或时间戳。")
        try:
            return int((now_seconds - older_than_days * 86_400) * 1_000_000_000)
        except OverflowError as exc:
            raise ValueError("保留期超出可计算范围。") from exc

    @staticmethod
    def _retention_reason(state: AgentState, header: dict[str, Any], pending: dict[str, Any] | None) -> str:
        if pending is not None:
            return "存在未决工具结果"
        if "draft_prompt" in header:
            return "分支原文待编辑"
        if header.get("navigation_pending"):
            return "历史节点待继续"
        if not state.finished or state.stop_reason != "done":
            return f"未完成（{state.stop_reason or 'ready'}）"
        return ""

    def _read_for_retention(self, session_id: str, path: Path, info: os.stat_result):
        state, valid_end, header, pending = self._read_path(session_id, path)
        if valid_end != info.st_size:
            raise ValueError("会话日志有不完整尾行。")
        if self._file_stamp(self._plain_stat(path)) != self._file_stamp(info):
            raise ValueError("读取期间会话日志已变化。")
        return header, self._retention_reason(state, header, pending)

    def retention_plan(
        self, older_than_days: float, *, workspace: str | Path | None = None,
        now: datetime | float | None = None, limit: int | None = None, archived: bool = False,
    ) -> dict[str, Any]:
        """只读预览：列出超过保留期且可归档/清理的会话及受保护原因。"""
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("limit 必须是正整数。")
        cutoff_ns = self._retention_cutoff(older_than_days, now)
        root = Path(workspace).resolve() if workspace is not None else None
        entries = []
        archive_root = self._archive_root()
        scan_root = archive_root if archived else self.root
        for session_id in self._list_sessions(scan_root):
            path = scan_root / f"{session_id}.jsonl"
            name, workspace_path, stamp, modified_ns = "", None, None, 0
            try:
                info = self._plain_stat(path)
                modified_ns = info.st_mtime_ns
                if modified_ns >= cutoff_ns:
                    continue
                header, reason = self._read_for_retention(session_id, path, info)
                workspace_path = header.get("workspace")
                if root is not None and (workspace_path is None or Path(workspace_path).resolve() != root):
                    continue
                name = header.get("name") or " ".join(header["task"].split())[:80]
                stamp = self._file_stamp(info)
            except (OSError, ValueError, RuntimeError) as exc:
                if root is not None:
                    continue
                reason = f"无法读取：{type(exc).__name__}"
            entries.append({"session_id": session_id, "name": name, "workspace": workspace_path,
                            "modified_ns": modified_ns, "eligible": not reason, "reason": reason,
                            "stamp": stamp})
        entries.sort(key=lambda entry: (entry["modified_ns"], entry["session_id"]))
        if limit is not None:
            keep = {entry["session_id"] for entry in [item for item in entries if item["eligible"]][:limit]}
            entries = [entry for entry in entries if not entry["eligible"] or entry["session_id"] in keep]
        return {"cutoff_ns": cutoff_ns, "archived": archived,
                "older_than_days": older_than_days, "entries": entries}

    def _purge_archive(self, session_id: str, source: Path, info: os.stat_result) -> bool:
        # 普通路径 unlink 无法保证校验后仍指向同一对象。
        if os.name != "nt" or not (info.st_dev and info.st_ino):
            return False
        expected = self._file_stamp(info)
        try:
            with open_for_archive_purge(source) as (file, mark_for_deletion):
                opened = os.fstat(file.fileno())
                # Windows 的路径与句柄 stat 可能给出不同的 st_ctime 语义。
                if (not self._is_plain_stat(opened) or not os.path.samestat(opened, info)
                        or (opened.st_size, opened.st_mtime_ns) != (info.st_size, info.st_mtime_ns)):
                    return False
                state, valid_end, header, pending = self._replay(session_id, file)
                if valid_end != opened.st_size:
                    raise ValueError("会话日志有不完整尾行。")
                reason = self._retention_reason(state, header, pending)
                if reason:
                    raise ValueError(f"会话受保护：{reason}。")

                self._archive_root()
                before_delete = os.fstat(file.fileno())
                current = source.lstat()
                if (not self._is_plain_stat(before_delete) or not self._is_plain_stat(current)
                        or self._file_stamp(before_delete) != self._file_stamp(opened)
                        or self._file_stamp(current) != expected):
                    return False
                mark_for_deletion()
        except OSError as exc:
            if isinstance(exc, FileNotFoundError) or getattr(exc, "winerror", None) == 32:
                return False
            raise
        return True

    def _apply_retention(
        self, session_id: str, action: str, cutoff_ns: int | None, stamp: tuple[int, ...] | None,
    ) -> bool:
        with self._locked(session_id):
            active, archived = self._path(session_id), self._archived_path(session_id)
            source, target = (active, archived) if action == "archive" else (archived, active)
            try:
                info = self._plain_stat(source)
            except FileNotFoundError:
                if action == "restore":
                    raise
                return False
            if cutoff_ns is not None and info.st_mtime_ns >= cutoff_ns:
                raise ValueError("会话在保留期内。")
            if stamp is not None and self._file_stamp(info) != stamp:
                if action == "purge":
                    return False
                raise ValueError("预览后会话已变化，请重新运行。")
            if action != "purge":
                _, reason = self._read_for_retention(session_id, source, info)
                if reason:
                    raise ValueError(f"会话受保护：{reason}。")
                if action == "archive":
                    target.parent.mkdir(exist_ok=True)
            self._archive_root()
            try:
                target.lstat()
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(f"目标目录已有同 ID 会话：{session_id}")
            if action == "purge":
                return self._purge_archive(session_id, source, info)
            os.replace(source, target)
            return True

    def archive(self, session_id: str, *, cutoff_ns: int | None = None, stamp: tuple[int, ...] | None = None) -> bool:
        return self._apply_retention(session_id, "archive", cutoff_ns, stamp)

    def restore(self, session_id: str) -> bool:
        return self._apply_retention(session_id, "restore", None, None)

    def purge(self, session_id: str, *, cutoff_ns: int | None = None, stamp: tuple[int, ...] | None = None) -> bool:
        return self._apply_retention(session_id, "purge", cutoff_ns, stamp)
