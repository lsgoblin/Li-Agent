"""委派结果只引用可核对的子会话证据。活动句柄仅属于本次聊天。"""

import asyncio
import json
from dataclasses import dataclass, field
from time import monotonic

from agent_core.state import PROTECTED_STOPS

from ...core.diagnostics import tool_evidence
from ...core.disk import run_disk
from ...core.export import redact


@dataclass
class Control:
    started: float = field(default_factory=monotonic)
    worker: asyncio.Task | None = None
    status: str = "running"
    requested: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def elapsed_ms(self):
        return int((monotonic() - self.started) * 1000)


_active: dict[tuple, Control] = {}


def register(store, parent, child, control):
    control.worker = asyncio.current_task()
    _active[store, parent, child] = control


def unregister(store, parent, child):
    control = _active.pop((store, parent, child), None)
    if control:
        control.closed.set()


async def stop_child(store, parent, child):
    control = _active.get((store, parent, child))
    if not control:
        return False
    if not control.requested:
        worker = control.worker
        if worker.done() or worker.cancelling():
            return False
        control.requested = worker.cancel()
    await control.closed.wait()
    return control.requested


def _redact_text(record, secrets):
    # 只过滤内容。短占位密钥可能恰好是协议键、状态或会话 ID 的子串。
    return {key: redact(value, secrets) if key in ("body", "changes", "tests", "unresolved") else value
            for key, value in record.items()}


def result_record(snapshot, status, detail, elapsed_ms, secrets):
    state = snapshot.state
    reason = "interrupted_tools" if snapshot.pending else state.stop_reason
    evidence = tool_evidence(state.messages, set(snapshot.header["approved_nodes"]))
    change, check = evidence["last_change"], evidence["last_check"]
    return _redact_text({
        "status": status, "stop_reason": reason or None, "elapsed_ms": elapsed_ms,
        "body": detail or None,
        "changes": state.messages[change - 1]["content"].splitlines()[0] if change else None,
        "tests": f'{check["kind"]} exit_code={check["exit_code"]} (#{check["node"]})' if check else None,
        "evidence": f'{state.session_id}#{len(state.messages)}',
        "unresolved": "未决工具，请人工核对" if snapshot.pending else (reason if not state.finished else None),
    }, secrets)


def hide_content(record):
    """父级尚未通过结果策略或已被屏蔽时，只保留状态与定位信息。"""
    return {**record, "body": None, "changes": None, "tests": None, "unresolved": None}


def _read_tasks(store, parent, child, secrets):
    source = store.snapshot(parent)
    links = source.header["delegations"]
    rows = []
    # 兼容只有 delegated_from 的旧会话。导入和分叉不能获得原委派的归属。
    for sid in ([child] if child is not None else store.delegation_candidates(parent)):
        try:
            snapshot = store.snapshot(sid)
        except (OSError, ValueError, RuntimeError):
            continue
        header = snapshot.header
        if (header.get("delegated_from") != parent or header.get("parent_session_id")
                or header.get("imported_from_session_id") or header.get("workspace") != source.header.get("workspace")):
            continue
        link = links.get(sid)
        if not link and "delegation_call" in header:
            continue
        if link and header.get("delegation_call") != [link["step"], link["call_id"]]:
            continue
        state = snapshot.state
        pending = snapshot.pending
        saved = link.get("result") if link else None
        if not saved:
            reason = "interrupted_tools" if pending else state.stop_reason
            status = "done" if state.finished else (
                "cancelled" if reason == "cancelled" else
                "failed" if reason and reason not in ("requires_approval", "interrupted_tools") else "unknown")
            body = state.messages[-1].get("content") if state.finished else None
            saved = result_record(snapshot, status, body, None, secrets)
            if link:
                saved = hide_content(saved)
        rows.append({
            **saved, "parent_session_id": parent, "child_session_id": sid,
            "call_id": link["call_id"] if link else None, "step": link["step"] if link else None,
            "delivered": len(source.state.messages) > link["offset"] if link else None,
            "pending_tools": [c["function"]["name"] for c in pending["assistant"]["tool_calls"]] if pending else [],
        })
    if child is not None and not rows:
        raise ValueError("当前父会话中没有该子任务。")
    return [_redact_text(row, secrets) for row in rows]


async def list_children(store, parent, child=None, *, secrets=()):
    rows = await run_disk(_read_tasks, store, parent, child, secrets)
    for row in rows:
        control = _active.get((store, parent, row["child_session_id"]))
        if control:
            row.update(status=control.status, elapsed_ms=control.elapsed_ms)
    return rows


def delivery_request(source, child):
    """只补齐一条明确的委派调用。混合批次无法推断其他工具是否执行。"""
    link = source.header["delegations"].get(child)
    if not link or source.header.get("imported_from_session_id"):
        raise ValueError("没有可核对的原始委派调用。")
    if len(source.state.messages) > link["offset"]:
        return None
    pending = source.pending
    if (source.state.stop_reason in PROTECTED_STOPS or not pending
            or pending["step"] != link["step"] or "approval_token" in pending
            or len(pending["assistant"]["tool_calls"]) != 1):
        raise ValueError("无法独立确认该批工具的结果，禁止补交。")
    call = pending["assistant"]["tool_calls"][0]
    args = json.loads(call["function"]["arguments"])
    if (call["id"] != link["call_id"] or call["function"]["name"] != "delegate_task"
            or not isinstance(args, dict) or set(args) != {"task"} or not isinstance(args["task"], str)):
        raise ValueError("原委派参数不匹配。")
    return args


def verify_completion(source, snapshot, args):
    header = snapshot.header
    link = source.header["delegations"][snapshot.state.session_id]
    if (header.get("delegated_from") != source.state.session_id or header.get("task") != args["task"]
            or header.get("delegation_call") != [link["step"], link["call_id"]]
            or header.get("imported_from_session_id") or header.get("parent_session_id")
            or not header.get("delegation_scope") or not header.get("workspace")
            or header["workspace"] != source.header.get("workspace")
            or header.get("endpoint_id") != source.header.get("endpoint_id")
            or snapshot.pending or not snapshot.state.finished or snapshot.state.turn_start_step
            or link.get("result", {}).get("status", "done") != "done"):
        raise ValueError("子会话未完成、有未决工具或委派绑定不匹配，禁止补交。")
    return link


def append_delivery(store, source, args, message, limit):
    state, pending = source.state, source.pending
    state.messages.extend([pending["assistant"], message])
    state.step, state.tokens_in, state.tokens_out = pending["step"], pending["tokens_in"], pending["tokens_out"]
    signature = json.dumps(["delegate_task", args], ensure_ascii=False, sort_keys=True)
    if state.record_action(signature, limit):
        state.stop_reason = "no_progress"
    store.append_step(state.session_id, state)
