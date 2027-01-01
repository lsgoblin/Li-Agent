"""只读任务组的持锁创建、限额派发、结果核对和补交。"""

from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
from inspect import isawaitable
import json
from time import monotonic
from uuid import uuid4

from agent_core.state import PROTECTED_STOPS
from agent_core.tools import ToolPersistenceError, current_tool_call_id

from coding_agent.plugin_runtime.interfaces import interface, dependency
from coding_agent.host.policy import AGENTS_ID, selected
from coding_agent.host.config import Config
from coding_agent.host.session.delegation_log import first_options, group_delivery
from coding_agent.host.disk import run_disk as _disk
from coding_agent.host.session.export import known_keys, redact
from coding_agent.host.extensions import can_borrow_extensions, sources_current
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host.events import PluginEvents
from coding_agent.plugin_runtime.hooks import filter_result
from coding_agent.host.permissions import READ_ONLY, check_tool
from coding_agent.host import delegation, subagent_roles
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import session_binding


def _group_members(group):
    agents = interface("builtin.agents")
    return tuple(agents.Member(group["group_id"], item["item_id"], item["child_session_id"],
                               item["call_id"], group["step"]) for item in group["items"])


def _group_view(store, source, group, secrets, *, active=None, final=False):
    """只采信能和原始子轮对应的父级结果。重开时缺失的成员不能自动排队。"""
    agents = interface("builtin.agents")
    subagent = dependency("builtin.agents", "delegation@1")
    members = _group_members(group)
    rows, results = [], []
    delivered = source.state.step >= group["step"]
    for m, item in zip(members, group["items"]):
        row = dict(item_id=m.item_id, child_session_id=m.child_session_id, call_id=m.call_id,
                   turn=m.turn, role=item["profile"]["role"], model=redact(item["profile"]["model"], secrets),
                   status="queued", stop_reason=None, elapsed_ms=None, evidence=None, body=None)
        try:
            snapshot = store.snapshot(m.child_session_id)
            link = subagent.group_link(source, snapshot, m.group_id, item, secrets,
                                       running=bool(active and m in active.running))
            if saved := link.get("result"):
                row.update(saved)
                if not delivered:
                    row.update(subagent.hide_content(saved))
                results.append(agents.Result(m, saved["status"], saved["evidence"]))
            elif active and m in active.running:
                row["status"] = "running"
            elif not active:
                row["status"] = "blocked"
        except (OSError, ValueError, RuntimeError):
            row.update(status="blocked", stop_reason="unverified")
        rows.append(row)
    decision = agents.reconcile(members, results, cancel_all=bool(group.get("reason")))
    status = decision.status
    if any(r["status"] == "blocked" for r in rows) or not (delivered or active or final):
        status = "blocked"
    elif active and not delivered:
        status = "running"
    return {"group_id": group["group_id"], "step": group["step"], "status": status, "items": rows,
            "reason": group.get("reason"), "delivered": delivered}


async def list_groups(parent, config, *, store, group_id=None):
    agents = interface("builtin.agents")
    source = await _disk(store.snapshot, parent)
    groups = source.header["delegation_groups"]
    if (source.header.get("delegated_from") or source.header.get("imported_from_session_id")
            or group_id is not None and group_id not in groups):
        raise ValueError("当前父会话中没有该任务组。")
    secrets = (config.api_key, *known_keys(config), *config.export_secrets_from_env())
    views = []
    for gid in ([group_id] if group_id is not None else groups):
        active = agents.active_group(id(store), parent, gid)
        view = await _disk(_group_view, store, source, groups[gid], secrets, active=active)
        for row in view["items"]:
            for key in ("item_id", "role", "model", "stop_reason", "body", "unresolved"):
                if key in row:
                    row[key] = redact(row[key], secrets)
        views.append(view)
    return views


async def stop_group(store, parent, group_id, item_id=None):
    """控制权只在持有原存储实例的前台有效，不从日志恢复。"""
    agents = interface("builtin.agents")
    return await agents.stop_group(id(store), parent, group_id, item_id)


def _commit_group(store, parent, group_id, config, *, reason=""):
    """父锁内最后一次核对全部成员，再写入唯一的有序批次。"""
    source = store.snapshot(parent)
    if not source.pending or source.pending.get("group_id") != group_id:
        raise ValueError("没有该组的待交付批次。")
    group = source.header["delegation_groups"][group_id]
    secrets = (config.api_key, *known_keys(config))
    with ExitStack() as locks:
        for item in group["items"]:
            locks.enter_context(store.claim(item["child_session_id"]))
        if not selected(config, AGENTS_ID) or config.execution_stopped(delegation_parent=parent):
            reason = "revoked"
        if reason and not group.get("reason"):
            store.stop_group(parent, group_id, reason)
            source = store.snapshot(parent)
            group = source.header["delegation_groups"][group_id]
        view = _group_view(store, source, group, secrets, final=True)
        if view["status"] in ("blocked", "running"):
            view["status"] = "blocked"
            return view
        state = group_delivery(source.state, source.header, source.pending)
        store.append_step(parent, state)
        return _group_view(store, store.snapshot(parent), group, secrets)


def _group_capacity(store, parent, caps):
    config = caps.config
    config.check_workspace_binding()
    if (not selected(config, AGENTS_ID) or config.execution_stopped(delegation_parent=parent)
            or not sources_current(caps.extensions)
            or caps.extensions.active and not can_borrow_extensions(caps.extensions, config)):
        return 0, True
    limit = min(2, config.max_parallel_calls or 2)
    if config.max_model_requests or config.max_tool_calls or config.max_active_seconds:
        usage = security_report(store, parent)
        for kind, maximum in (("model", config.max_model_requests), ("tool", config.max_tool_calls)):
            if maximum:
                limit = min(limit, max(0, maximum - usage[kind]))
        if config.max_active_seconds and usage.get("active_ns", 0) >= config.max_active_seconds * 1e9:
            limit = 0
    return limit, False


def _collect_member(store, parent, member, response, reason, secrets, elapsed_ms):
    agents = interface("builtin.agents")
    subagent = dependency("builtin.agents", "delegation@1")
    child = member.child_session_id
    with store.claim(child):
        snapshot = store.snapshot(child)
        if (snapshot.header.get("delegated_from") != parent
                or snapshot.header.get("group_member") != {"group_id": member.group_id, "item_id": member.item_id}
                or snapshot.header.get("delegation_call") != [member.step, member.call_id]
                or snapshot.header["delegation_turn"] != member.turn):
            raise ToolPersistenceError("组成员绑定已变化，禁止保存结果。")
        saved = response.meta.get("delegation_result") if response else None
        if saved is None:
            # 排队取消、未获得预留、分发前撤权均可能没有进入子循环。
            if not snapshot.pending and not snapshot.state.stop_reason:
                snapshot.state.stop_reason = reason or "denied"
                store.append_step(child, snapshot.state)
            status = "cancelled" if reason == "cancelled" else "failed"
            detail = "委派预算已耗尽。" if reason == "exhausted" else "未完成委派。"
            saved = subagent.result_record(snapshot, status, detail, elapsed_ms, secrets)
            if status == "cancelled":
                saved = subagent.hide_content(saved)
        elif (response.meta.get("child_session_id") != child or response.meta.get("delegation_turn") != member.turn
              or saved["evidence"] != f"{child}#{len(snapshot.state.messages)}"):
            raise ToolPersistenceError("委派组结果归属无法确认。")
        binding = dict(group_id=member.group_id, item_id=member.item_id, step=member.step,
                       call_id=member.call_id, turn=member.turn)
        store.record_delegation(parent, child, member=binding, result=saved)
        status = "blocked" if snapshot.pending or snapshot.state.stop_reason == "requires_approval" else saved["status"]
        return agents.Result(member, status, saved["evidence"])


async def send_group(parent: str, items: list[dict], config: Config, *, store: SessionStore,
                     session_config, dispatch_child, on_update=None, extension_runtime=None):
    """Chat 显式发起一组只读新会话，等待整批交付。"""
    if not selected(config, AGENTS_ID):
        raise PermissionError(f"{AGENTS_ID} 未启用")
    agents = interface("builtin.agents")
    items = deepcopy(items)
    agents.validate_items(items)
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        if (not source.load().finished or source.header.get("delegated_from")
                or source.header.get("imported_from_session_id") or source.header["version"] != 2
                or not all(source.header.get(k) for k in ("workspace", "endpoint_id", "preset"))):
            raise ValueError("请在已完成的原父会话中发起任务组。")
        bound = await _disk(session_config, config, source.header)
        if not selected(bound, AGENTS_ID):
            raise PermissionError(f"{AGENTS_ID} 未启用")
        runtime = await AgentBuilder.build(bound, extension_runtime)
        proposed = source.state.next_turn("/subagents group start " + json.dumps(items, ensure_ascii=False))
        async with runtime.turn(proposed.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if (caps.scoped or "delegate_task" not in caps.registry.names()
                    or bound.execution_stopped(delegation_parent=parent)):
                raise PermissionError("当前权限不允许委派。")
            plugins = PluginEvents(caps.extensions, caps.config, source.state, protected=caps.protected)
            if not await plugins.allow("before_agent_start"):
                raise PermissionError("插件不允许启动委派。")
            return await _run_group(store, source, caps, items, on_update, dispatch_child)


async def _run_group(store, source, caps, items, on_update, dispatch_child):
    agents = interface("builtin.agents")
    subagent = dependency("builtin.agents", "delegation@1")
    parent = source.state.session_id
    config = caps.config
    secrets = (config.api_key, *known_keys(config))
    policy = delegation.capture(config, caps.registry.names())
    base = delegation.restore(config, {"delegated_from": parent, "delegation_scope": policy})
    group_id, step = uuid4().hex, source.state.step + 1
    bindings, prepared, started = {}, {}, {}

    async def dispatch(**kwargs):
        member = bindings[current_tool_call_id.get()]
        return await dispatch_child(**kwargs, config=config, store=store, parent=parent, policy=policy,
                                    choose_approval=None, skill_catalog=caps.catalog, direct=True, group_member=member)

    async def filter_member(result, *, hidden):
        if hidden and "delegation_result" in result.meta:
            result.meta["delegation_result"] = subagent.hide_content(result.meta["delegation_result"])

    tools = caps.execution_tools(Security(store, parent, config), dispatch_child=dispatch, on_child_result=filter_member)
    delegate = tools.get("delegate_task").execute
    children = []
    for item in items:
        name = item["item_id"]
        args = {k: v for k, v in item.items() if k != "item_id"}
        try:
            child = await _disk(subagent_roles.resolve, base, role=item["role"], model=item.get("model"))
            if child.effective_permissions != "read-only" or not set(child._delegated_tools) <= READ_ONLY:
                raise ValueError("仅支持只读角色和只读工具。")
            checked = await caps.scope.prepare(delegate, args)
            if not checked:
                raise PermissionError("委派策略拒绝该成员。")
        except (ValueError, OSError) as exc:
            raise ValueError(redact(f"成员 {name}：{exc}", secrets)) from None
        prepared[name] = checked
        children.append(child)

    def begin():
        if not selected(config, AGENTS_ID) or config.execution_stopped(delegation_parent=parent):
            raise PermissionError("当前权限不允许创建任务组。")
        entries = []
        for item, child in zip(items, children):
            call = "manual_" + uuid4().hex
            name = item["item_id"]
            sid = store.new_session(item["task"], workspace=child.workspace, initial_model=child.model,
                                    endpoint_id=child.endpoint_id, delegated_from=parent, delegation_call=[step, call],
                                    delegation_scope=delegation.capture(child, child._delegated_tools),
                                    child_profile=child.child_profile.binding, preset=session_binding(child),
                                    group_member={"group_id": group_id, "item_id": name})
            entries.append(dict(item_id=name, child_session_id=sid, call_id=call, turn=1,
                                profile=child.child_profile.binding, task=item["task"]))
            bindings[call] = agents.Member(group_id, name, sid, call, step)
        store.begin_group(parent, group_id, step, entries)

    async def execute(member):
        started[member] = monotonic()
        token = current_tool_call_id.set(member.call_id)
        try:
            async def update(result):
                if on_update and result.meta.get("delegation_status") == "running":
                    sent = on_update(f"任务组 {group_id} · {member.item_id} · {result.content}")
                    if isawaitable(sent):
                        await sent

            return await prepared[member.item_id](on_update=update)
        finally:
            current_tool_call_id.reset(token)

    async def collect(member, response, reason):
        elapsed = int((monotonic() - started[member]) * 1000) if member in started else 0
        return await _disk(_collect_member, store, parent, member, response, reason, secrets, elapsed)

    await _disk(begin)
    return await agents.run_group(
        id(store), parent, bindings.values(), capacity=lambda: _disk(_group_capacity, store, parent, caps),
        execute=execute, collect=collect,
        deliver=lambda reason: _disk(_commit_group, store, parent, group_id, config, reason=reason),
    )


async def deliver_group(parent, group_id, config, *, store, session_config, extension_runtime=None):
    """只补交已有全部成员证据、仅缺最终快照的组。不能补跑或重建被隐藏的正文。"""
    subagent = dependency("builtin.agents", "delegation@1")
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        group = source.header["delegation_groups"].get(group_id)
        if not group or source.header.get("imported_from_session_id"):
            raise ValueError("没有可核对的原始任务组。")
        if source.state.step >= group["step"]:
            return False
        if (not source.pending or source.pending.get("group_id") != group_id
                or source.state.stop_reason in PROTECTED_STOPS):
            raise ValueError("待交付批次不匹配。")
        bound = await _disk(session_config, config, source.header)
        if not selected(bound, AGENTS_ID):
            raise PermissionError(f"{AGENTS_ID} 未启用")
        runtime = await AgentBuilder.build(bound, extension_runtime)
        async with runtime.turn(source.state.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if caps.scoped or "delegate_task" not in caps.registry.names():
                raise PermissionError("当前权限不允许交付委派组。")
            secrets = (bound.api_key, *known_keys(bound))
            for item in group["items"]:
                sid = item["child_session_id"]
                snapshot = await _disk(store.snapshot, sid)
                link = subagent.group_link(source, snapshot, group_id, item, secrets)
                if "result" not in link:
                    raise ValueError("组成员结果缺失，禁止补交。")
                child = await _disk(session_config, bound, snapshot.header)
                args = {"task": item["task"], **first_options(item["profile"])}
                if (child.execution_stopped() or child.effective_permissions != "read-only"
                        or not await check_tool(caps.config, caps.extensions, "delegate_task", args)):
                    raise PermissionError("组成员已撤权，禁止补交。")
                saved = link["result"]
                if saved["body"] is not None:
                    result = subagent.delegation_result(item["task"], redact(child.model, secrets), sid, saved["status"],
                                               saved["status"], saved["body"], profile=child.child_profile)
                    result.meta.update(delegation_result=saved, delegation_turn=1)

                    async def save(filtered, *, hidden):
                        if hidden:
                            await _disk(store.record_delegation, parent, sid, hidden=True)

                    await filter_result(caps.extensions, "delegate_task", result, on_result=save)
            view = await _disk(_commit_group, store, parent, group_id, bound)
            if not view["delivered"]:
                raise ValueError("委派组存在未决或证据冲突，禁止补交。")
            return True
