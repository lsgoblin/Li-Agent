"""委派结果只引用可核对的子会话证据。活动句柄仅属于本次聊天。"""

import asyncio
import json
from dataclasses import dataclass, field
from time import monotonic

from agent_core.state import PROTECTED_STOPS

from coding_agent.host.session.delegation_log import first_options, hide_content
from coding_agent.host.session.diagnostics import tool_evidence
from coding_agent.host.disk import run_disk
from coding_agent.host.session.export import redact


@dataclass
class Control:
    started: float = field(default_factory=monotonic)
    worker: asyncio.Task | None = None
    status: str = "running"
    requested: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    steering: list[str] = field(default_factory=list)
    accepting: bool = False

    def has_steering(self):
        return bool(self.steering)

    def observe(self, event):
        # 最后一次消息边界过后，落盘和计量期间不再接受调整。
        if event.kind == "turn_start":
            self.accepting = True
        elif event.kind == "message_end" and not event.data["message"].get("tool_calls"):
            self.accepting = False
        elif event.kind == "turn_end" and event.data.get("stop_reason"):
            self.accepting = False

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


def queue_steering(store, parent, child, text):
    control = _active.get((store, parent, child))
    if (not control or not control.accepting or control.requested or control.worker.cancelling()
            or not isinstance(text, str) or not text.strip()):
        raise ValueError("当前子任务无法接收调整，请在运行中发送，或完成后用 send 追问。")
    control.steering.append(text)


def _redact_text(record, secrets):
    # 只过滤内容。短占位密钥可能恰好是协议键、状态或会话 ID 的子串。
    return {key: redact(value, secrets) if key in ("body", "changes", "tests", "unresolved", "role", "model") else value
            for key, value in record.items()}


def result_record(snapshot, status, detail, elapsed_ms, secrets):
    state = snapshot.state
    reason = "interrupted_tools" if snapshot.pending else state.stop_reason
    evidence = tool_evidence(state.messages, set(snapshot.header["approved_nodes"]))
    change, check = evidence["last_change"], evidence["last_check"]
    start = snapshot.header["delegation_start"]
    if change and change <= start:
        change = None
    if check and check["node"] <= start:
        check = None
    return _redact_text({
        "status": status, "stop_reason": reason or None, "elapsed_ms": elapsed_ms,
        "body": detail or None,
        "changes": state.messages[change - 1]["content"].splitlines()[0] if change else None,
        "tests": f'{check["kind"]} exit_code={check["exit_code"]} (#{check["node"]})' if check else None,
        "evidence": f'{state.session_id}#{len(state.messages)}',
        "unresolved": "未决工具，请人工核对" if snapshot.pending else (reason if not state.finished else None),
    }, secrets)


def _matches(source, snapshot, link, *, original_group=False):
    header = snapshot.header
    profile = header.get("child_profile")
    same_endpoint = header.get("endpoint_id") == source.header.get("endpoint_id")
    if profile:
        same_endpoint = (profile["endpoint"] == header.get("endpoint_id")
                         and profile["model"] == header.get("selected_model")
                         and profile["parent_endpoint"] == source.header.get("endpoint_id"))
    call = header.get("group_call" if original_group else "delegation_call")
    turn = 1 if original_group else header["delegation_turn"]
    return bool(link and header.get("delegated_from") == source.state.session_id
                and call == [link["step"], link["call_id"]] and turn == link["turn"]
                and not header.get("imported_from_session_id") and not header.get("parent_session_id")
                and not source.header.get("imported_from_session_id")
                and header.get("delegation_scope") and header.get("workspace")
                and header["workspace"] == source.header.get("workspace")
                and header.get("endpoint_id") and same_endpoint and link.get("profile") == profile
                and header.get("preset") == source.header.get("preset"))


def reusable(source, snapshot):
    link = source.header["delegations"].get(snapshot.state.session_id)
    return bool(_matches(source, snapshot, link) and snapshot.state.finished and not snapshot.pending
                and len(source.state.messages) > link["offset"]
                and link.get("result", {}).get("status") == "done"
                and link["result"].get("body") is not None
                and link["result"]["evidence"] == f"{snapshot.state.session_id}#{len(snapshot.state.messages)}")


def group_link(source, snapshot, group_id, item, secrets, *, running=False):
    """只读取原始轮的已存结果。续聊后以首轮的结束节点为准。"""
    sid = item["child_session_id"]
    latest = source.header["delegations"][sid]
    link = source.header["delegation_history"].get(sid, [latest])[0]
    header = snapshot.header
    # 只有已交付且回放确认首轮边界时，才按冻结的组调用查询独立追问前的结果。
    detached = (header.get("delegation_call") is None and "group_end" in header
                and source.state.step >= link["step"] and bool(link.get("result")))
    historical = latest["turn"] > 1 or detached
    if (snapshot.state.session_id != sid
            or not _matches(source, snapshot, link if detached else latest, original_group=detached)
            or link.get("group_id") != group_id or link.get("item_id") != item["item_id"]
            or header.get("group_member") != {"group_id": group_id, "item_id": item["item_id"]}
            or header.get("group_call") != [link["step"], item["call_id"]]
            or header["task"] != item["task"] or link["turn"] != 1
            or not historical and snapshot.pending and not running):
        raise ValueError("组成员绑定不匹配或有未决操作。")
    saved = link.get("result")
    if saved:
        end = header.get("group_end") if historical else len(snapshot.state.messages)
        if (not end or saved["evidence"] != f"{sid}#{end}"
                or not historical and saved["stop_reason"] != (snapshot.state.stop_reason or None)
                or saved["stop_reason"] in ("interrupted_tools", "requires_approval")):
            raise ValueError("组成员证据不匹配。")
        if saved["status"] == "done" and saved["body"] is not None:
            body = snapshot.state.messages[end - 1].get("content") or "子会话没有返回正文。"
            if redact(body, secrets) != redact(saved["body"], secrets):
                raise ValueError("组成员正文不匹配。")
    return link


def _read_tasks(store, parent, child, secrets, turn):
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
        latest = links.get(sid)
        if not latest and "delegation_call" in header:
            continue
        count = latest["turn"] if latest else 1
        if turn is not None and not 1 <= turn <= count:
            continue
        historical = turn is not None and turn < count
        link = source.header["delegation_history"][sid][turn - 1] if historical else latest
        state = snapshot.state
        pending = None if historical or (link and not _matches(source, snapshot, link)) else snapshot.pending
        saved = link.get("result") if link else None
        if link and "group_id" in link:
            group = source.header["delegation_groups"][link["group_id"]]
            item = next(i for i in group["items"] if i["child_session_id"] == sid)
            try:
                group_link(source, snapshot, link["group_id"], item, secrets)
            except ValueError:
                saved = hide_content(saved) if saved else None
                if saved:
                    saved.update(status="unknown", unresolved="组成员证据待核对")
        if not saved and link and not _matches(source, snapshot, link):
            # 父级关联已写但子级新轮尚未落盘，不能错认上一轮已经完成。
            saved = dict(status="unknown", stop_reason=None, elapsed_ms=None, body=None,
                         changes=None, tests=None, evidence=None, unresolved="续聊绑定未确认，请人工核对")
            pending = None
        if not saved:
            reason = "interrupted_tools" if pending else state.stop_reason
            status = "done" if state.finished else (
                "cancelled" if reason == "cancelled" else
                "failed" if reason and reason not in ("requires_approval", "interrupted_tools") else "unknown")
            body = state.messages[-1].get("content") if state.finished else None
            saved = result_record(snapshot, status, body, None, secrets)
            if link:
                saved = hide_content(saved)
        profile = (link or {}).get("profile", {})
        rows.append({
            "role": profile.get("role"), "model": profile.get("model", header.get("selected_model")),
            "model_source": profile.get("source", "parent"), "reasoning_effort": profile.get("effort"),
            **saved, "parent_session_id": parent, "child_session_id": sid,
            "turn": turn or count, "turn_count": count,
            "reusable": not historical and saved["status"] == "done" and reusable(source, snapshot),
            "call_id": link["call_id"] if link else None, "step": link["step"] if link else None,
            "delivered": len(source.state.messages) > link["offset"] if link else None,
            "pending_tools": [c["function"]["name"] for c in pending["assistant"]["tool_calls"]] if pending else [],
        })
    if child is not None and not rows:
        raise ValueError("当前父会话中没有该子任务。")
    return [_redact_text(row, secrets) for row in rows]


async def list_children(store, parent, child=None, *, secrets=(), turn=None):
    if turn is not None and (not child or type(turn) is not int or turn < 1):
        raise ValueError("请指定子会话和正整数轮次。")
    rows = await run_disk(_read_tasks, store, parent, child, secrets, turn)
    for row in rows:
        control = _active.get((store, parent, row["child_session_id"]))
        if control and row["turn"] == row["turn_count"]:
            row.update(status=control.status, elapsed_ms=control.elapsed_ms, reusable=False)
    return rows


def delivery_request(source, child):
    """只补齐一条明确的委派调用。混合批次无法推断其他工具是否执行。"""
    link = source.header["delegations"].get(child)
    if not link or source.header.get("imported_from_session_id"):
        raise ValueError("没有可核对的原始委派调用。")
    if len(source.state.messages) > link["offset"]:
        return None
    pending = source.pending
    if ("group_id" in link or source.state.stop_reason in PROTECTED_STOPS or not pending
            or pending["step"] != link["step"] or "approval_token" in pending
            or len(pending["assistant"]["tool_calls"]) != 1):
        raise ValueError("无法独立确认该批工具的结果，禁止补交。")
    call = pending["assistant"]["tool_calls"][0]
    args = json.loads(call["function"]["arguments"])
    options = first_options(link.get("profile")) if link["turn"] == 1 else {"child_session_id": child}
    if (call["id"] != link["call_id"] or call["function"]["name"] != "delegate_task"
            or not isinstance(args, dict) or not isinstance(args.get("task"), str)
            or args != {"task": args["task"], **options}):
        raise ValueError("原委派参数不匹配。")
    return args


def verify_completion(source, snapshot, args):
    header = snapshot.header
    link = source.header["delegations"][snapshot.state.session_id]
    if (not _matches(source, snapshot, link)
            or snapshot.state.messages[header["delegation_start"]]["content"] != args["task"]
            or snapshot.pending or not snapshot.state.finished
            or link.get("result", {}).get("status", "done") != "done"):
        raise ValueError("子会话未完成、有未决工具或委派绑定不匹配，禁止补交。")
    return link


def append_delivery(store, source, args, message, limit, *, direct=False):
    state, pending = source.state, source.pending
    state.messages.extend([pending["assistant"], message])
    state.step, state.tokens_in, state.tokens_out = pending["step"], pending["tokens_in"], pending["tokens_out"]
    signature = json.dumps(["delegate_task", args], ensure_ascii=False, sort_keys=True)
    if direct:
        state.finished = True
        state.stop_reason = "done"
    elif state.record_action(signature, limit):
        state.stop_reason = "no_progress"
    store.append_step(state.session_id, state)
