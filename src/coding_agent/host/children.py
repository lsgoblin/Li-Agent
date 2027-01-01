"""单项委派的执行、复用、审批接续与补交。子轮与父轮共用宿主传入的执行入口。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from functools import partial
from pathlib import Path
from uuid import uuid4

from agent_core.state import AgentState
from agent_core.tools import ToolPersistenceError, ToolResult, current_tool_call_id

from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.config import Config
from coding_agent.host.disk import run_disk as _disk
from coding_agent.host.session.export import known_keys, redact
from coding_agent.host.extensions import WorkspaceExtensions
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.host.events import PluginEvents
from coding_agent.plugin_runtime.hooks import filter_result
from coding_agent.host.permissions import check_tool
from coding_agent.host import delegation, subagent_roles
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import apply_preset, session_binding

ChildApproval = Callable[[str, dict], Awaitable[str | None]]


async def save_child_result(store, parent, result, *, hidden):
    subagent = interface("builtin.subagent")
    record = result.meta.get("delegation_result")
    if record is None:
        return
    if hidden:
        record = result.meta["delegation_result"] = subagent.hide_content(record)
    try:
        await _disk(store.record_delegation, parent, result.meta["child_session_id"], result=record)
    except (OSError, ValueError, RuntimeError):
        raise ToolPersistenceError("无法保存委派结果，请核对未决工具。") from None


def _reuse_child(store, source, snapshot, config, session_config):
    subagent = interface("builtin.subagent")
    if not subagent.reusable(source, snapshot):
        raise ValueError("子会话未正常交付、已被单独追问或不属于当前父会话。")
    sid = snapshot.state.session_id
    first = source.header["delegation_history"].get(sid, [source.header["delegations"][sid]])[0]
    if "group_id" in first:
        group = source.header["delegation_groups"][first["group_id"]]
        item = next(i for i in group["items"] if i["child_session_id"] == snapshot.state.session_id)
        subagent.group_link(source, snapshot, first["group_id"], item, (config.api_key, *known_keys(config)))
    bound = session_config(config, snapshot.header)
    different_model = bound.model != config.model or bound.endpoint_id != config.endpoint_id
    if bound.execution_stopped() or (different_model and not bound.child_profile):
        raise PermissionError("子会话模型已改变或宿主已撤权。")
    bound.check_workspace_binding()
    child_limit = bound.child_profile and bound.child_profile.max_model_requests
    if bound.max_model_requests or bound.max_active_seconds or child_limit:
        usage = security_report(store, source.state.session_id)
        child_usage = usage.get("children", {}).get(snapshot.state.session_id, {})
        if ((bound.max_model_requests and usage["model"] >= bound.max_model_requests)
                or (child_limit and child_usage.get("model", 0) >= child_limit)
                or (bound.max_active_seconds and usage.get("active_ns", 0) >= bound.max_active_seconds * 1e9)):
            raise PermissionError("委派预算已耗尽。")
    return bound


async def delegate_task(task: str, *, child_session_id=None, role=None, model=None,
                         session_config, check_images, execute_child, approval_details, decide_approval,
                         run_delegation, timeout,
                         config: Config, store: SessionStore, parent: str, skill_catalog,
                         policy: dict, choose_approval: ChildApproval | None,
                         on_update: Callable[[ToolResult], Awaitable[None]], direct=False,
                         group_member=None) -> ToolResult:
    subagent = interface("builtin.subagent")
    config = delegation.restore(config, {"delegated_from": parent, "delegation_scope": policy})
    if config.execution_stopped():
        return ToolResult(False, "宿主已停用委派")
    child_id = group_member.child_session_id if group_member else None
    turn = 1
    binding = [group_member.step, group_member.call_id] if group_member else None
    completed = None
    call_id = current_tool_call_id.get()
    control = subagent.Control()
    secrets = (config.api_key, *known_keys(config))
    if not direct and not config.auto_delegate:
        return ToolResult(False, "自动委派已关闭。")
    if not child_session_id and (role or model):
        try:
            config = await _disk(subagent_roles.resolve, config, role=role, model=model)
            # 将角色限制也写进原始上限，不依赖重开时的 TOML 保留只读边界。
            policy = delegation.capture(config, config._delegated_tools)
        except ValueError as exc:
            return ToolResult(False, redact(str(exc), secrets))
        except OSError:
            return ToolResult(False, "无法读取角色配置。")
    elif not child_session_id and config.subagent_models is not None and config.model not in config.subagent_models:
        return ToolResult(False, "主模型未获 subagentModels 委派授权。")

    def report(update) -> ToolResult:
        result = subagent.delegation_result(task, redact(config.model, secrets), child_id, update.status,
                                   update.label, update.detail, profile=config.child_profile)
        if child_id:
            result.meta["delegation_turn"] = turn
        return result

    def owned_snapshot():
        snapshot = store.snapshot(child_id)
        if (snapshot.header.get("delegation_call") != binding or snapshot.header["delegation_turn"] != turn
                or snapshot.header.get("delegated_from") != parent):
            raise ToolPersistenceError("子会话已切换到其他轮次，禁止读取或写入。")
        return snapshot

    async def observe(event):
        nonlocal completed
        control.observe(event)
        # 在原轮仍持有子会话锁时取证，独立 /open 的追问不属于此次调用。
        if event.kind == "run_end" and event.data.get("finished"):
            completed = await _disk(owned_snapshot)

    def finish(update):
        result = report(replace(update, detail=redact(update.detail, secrets)))
        if child_id:
            saved = subagent.result_record(completed or owned_snapshot(), update.status, update.detail,
                                           control.elapsed_ms, secrets)
            result.meta["delegation_result"] = saved
        return result

    async def notify(update):
        control.status = update.status
        if update.status == "cancelled" and not group_member:
            try:
                result = await _disk(finish, update)
                await save_child_result(store, parent, result, hidden=True)
            except (OSError, ValueError, RuntimeError) as exc:
                # 父级取消必须继续传播，不能因记录失败转为可继续执行的普通工具错误。
                result = report(replace(update, detail=f"无法保存委派结果（{type(exc).__name__}）。"))
        else:
            result = report(update)
        await on_update(result)

    def create_session() -> None:
        nonlocal child_id, binding
        step = store.load(parent).step + 1 if direct else store.pending(parent)["step"]
        binding = [step, call_id]
        profile = config.child_profile.binding if config.child_profile else None
        sid = store.new_session(task, workspace=config.workspace, initial_model=config.model,
                                endpoint_id=config.endpoint_id, delegation_call=binding,
                                delegated_from=parent, delegation_scope=policy, preset=session_binding(config),
                                child_profile=profile)
        try:
            if direct:
                store.begin_direct(parent, sid, task, call_id, 1, profile=profile)
            else:
                fields = {"profile": profile} if profile else {}
                store.record_delegation(parent, sid, call_id=call_id, **fields)
        except (OSError, ValueError, RuntimeError):
            raise ToolPersistenceError("无法关联委派调用，请核对未决工具。") from None
        child_id = sid

    def continue_session():
        nonlocal child_id, turn, config, binding, reuse_error
        source = store.snapshot(parent)
        snapshot = store.snapshot(child_session_id)
        try:
            config = _reuse_child(store, source, snapshot, config, session_config)
        except (ValueError, PermissionError) as exc:
            reuse_error = redact(str(exc), secrets)
            raise
        turn = snapshot.header["delegation_turn"] + 1
        initial = snapshot.load().next_turn(task)
        check_images(initial, config)
        try:
            if direct:
                step = store.begin_direct(parent, child_session_id, task, call_id, turn)
            else:
                step = source.pending["step"]
                store.record_delegation(parent, child_session_id, call_id=call_id, turn=turn)
            binding = [step, call_id]
            store.append_step(child_session_id, initial, delegation_call=binding)
        except (OSError, ValueError, RuntimeError):
            raise ToolPersistenceError("无法保存委派续聊，请核对未决工具。") from None
        child_id = child_session_id

    async def run_child(snapshot, initial):
        runtime = await AgentBuilder.build(config, catalog=skill_catalog)
        while True:
            state = await execute_child(snapshot.header["task"], config, store, initial, runtime=runtime,
                                   header=snapshot.header, has_steering=control.has_steering, on_event=observe)
            if state.stop_reason != "steered" or not control.steering:
                return state
            initial = state.steer(control.steering.pop(0))
            await _disk(store.append_step, child_id, initial)
            snapshot = await _disk(store.snapshot, child_id)

    async def decide(token, choice):
        control.accepting = True
        try:
            state = await decide_approval(child_id, token, choice, config, store=store,
                                          has_steering=control.has_steering, on_event=observe)
            if state.stop_reason != "steered" or not control.steering:
                return state
            with store.claim(child_id):
                initial = (await _disk(owned_snapshot)).load().steer(control.steering.pop(0))
                await _disk(store.append_step, child_id, initial)
                return await run_child(await _disk(store.snapshot, child_id), initial)
        finally:
            control.accepting = False

    async def start() -> AgentState:
        if group_member:
            if call_id != group_member.call_id:
                raise ToolPersistenceError("委派组调用不匹配。")
        elif child_session_id is None:
            await _disk(create_session)
        elif child_session_id not in (await _disk(store.snapshot, parent)).header["delegations"]:
            raise ValueError("当前父会话没有该委派。")
        with store.claim(child_session_id or child_id):
            if child_session_id is not None:
                await _disk(continue_session)
            if group_member:
                snapshot = await _disk(owned_snapshot)
                if (snapshot.header.get("group_member") != {"group_id": group_member.group_id,
                                                             "item_id": group_member.item_id}
                        or snapshot.header["task"] != task or snapshot.header.get("delegation_scope") != policy
                        or snapshot.header["child_profile"] != config.child_profile.binding
                        or snapshot.header.get("workspace") != str(Path(config.workspace).resolve())
                        or snapshot.header.get("preset") != session_binding(config)
                        or snapshot.header.get("selected_model") != config.model
                        or snapshot.header.get("endpoint_id") != config.endpoint_id
                        or snapshot.state.step or snapshot.pending or snapshot.state.stop_reason
                        or snapshot.header["request_metrics"] or snapshot.header.get("request_info")):
                    raise ToolPersistenceError("只读组成员绑定已变化，禁止派发。")
            subagent.register(store, parent, child_id, control)
            control.accepting = True
            try:
                await notify(subagent.DelegationUpdate("running", "运行中"))
                snapshot = await _disk(store.snapshot, child_id)
                return await run_child(snapshot, snapshot.load())
            finally:
                control.accepting = False

    def save_stop() -> str:
        if child_id is None:
            return ""
        with store.claim(child_id):
            state = owned_snapshot().load(allow_pending=True)
            if state.stop_reason == "interrupted_tools":
                return "子会话有未决工具，请核对工作区，禁止自动重放。"
            if state.stop_reason in ("", "requires_approval"):
                state.stop_reason = "cancelled"
                store.append_step(child_id, state)
        return ""

    async def choose(details):
        if choose_approval is None:
            return None
        return await choose_approval(child_id, details)

    reuse_error = None
    try:
        result = await run_delegation(
            start=start, save_stop=save_stop, notify=notify, timeout=timeout, control=control,
            approval_details=lambda: approval_details(child_id, config, store=store),
            choose_approval=choose,
            decide_approval=decide,
        )
        if child_session_id and not child_id:
            if reuse_error:
                return ToolResult(False, f"无法续聊，{reuse_error} 未新建会话。")
            return ToolResult(False, "无法续聊，请核对当前父会话的子任务 ID、完成状态、权限和占用情况。未新建会话。")
        try:
            return await _disk(finish, result)
        except (OSError, ValueError, RuntimeError):
            raise ToolPersistenceError("无法确认子会话结果，请核对未决工具。") from None
    finally:
        subagent.unregister(store, parent, child_id)


def new_delegation_parent(config: Config, store: SessionStore) -> str:
    """新 Chat 的首条手动命令先建立空闲父会话。启动记录不含待执行指令。"""
    config = apply_preset(config)
    parent = store.new_session("/subagents", workspace=config.workspace, initial_model=config.model,
                               endpoint_id=config.endpoint_id, preset=session_binding(config), plan_mode=config.plan_mode)
    with store.claim(parent):
        state = store.load(parent)
        state.messages.append({"role": "assistant", "content": "已开启本地子任务管理。"})
        state.finished, state.stop_reason = True, "done"
        store.append_step(parent, state)
    return parent


async def send_child(parent: str, child: str | None, task: str, config: Config, *, store: SessionStore,
                     session_config, dispatch_child, choose_child_approval: ChildApproval, on_update, extension_runtime=None,
                     role=None, model=None) -> ToolResult:
    """手动新建或续聊均经委派工具执行，父模型无需替用户重写要求。"""
    subagent = interface("builtin.subagent")
    if (child is None and not role) or (child is not None and (role is not None or model is not None)):
        raise ValueError("新建须指定角色，续聊不可更换角色或模型。")
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        if (not source.load().finished or source.header.get("delegated_from")
                or child is not None and child not in source.header["delegations"]):
            raise ValueError("请在已完成的原父会话中指定子会话。")
        bound = await _disk(session_config, config, source.header)
        runtime = await AgentBuilder.build(bound, extension_runtime)
        proposed = source.state.next_turn(f"/subagents {child or role} {task}")
        async with runtime.turn(proposed.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if caps.scoped or "delegate_task" not in caps.registry.names():
                raise PermissionError("当前权限不允许委派。")
            plugins = PluginEvents(caps.extensions, caps.config, source.state, protected=caps.protected)
            if not await plugins.allow("before_agent_start"):
                raise PermissionError("插件不允许启动委派。")
            dispatch = partial(dispatch_child, config=caps.config, store=store, parent=parent,
                               skill_catalog=caps.catalog, policy=delegation.capture(caps.config, caps.registry.names()),
                               choose_approval=choose_child_approval, direct=True)
            tools = caps.execution_tools(Security(store, parent, caps.config), dispatch_child=dispatch,
                                         on_child_result=partial(save_child_result, store, parent))
            call_id = "manual_" + uuid4().hex
            args = {"task": task, **({"child_session_id": child} if child else {"role": role})}
            if model is not None:
                args["model"] = model
            token = current_tool_call_id.set(call_id)
            try:
                result = await tools.get("delegate_task").execute(**args, on_update=on_update)
            finally:
                current_tool_call_id.reset(token)
            updated = await _disk(store.snapshot, parent)
            if updated.pending:
                message = {"role": "tool", "tool_call_id": call_id, "content": result.to_message()}
                await _disk(subagent.append_delivery, store, updated, args, message, bound.no_progress_limit, direct=True)
            return result


async def deliver_child(parent: str, child: str, config: Config, *, store: SessionStore,
                        session_config, extension_runtime: WorkspaceExtensions | None = None) -> bool:
    """显式补交成功结果，不调用模型或重新执行工具。"""
    subagent = interface("builtin.subagent")
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        args = subagent.delivery_request(source, child)
        if args is None:
            return False
        bound = await _disk(session_config, config, source.header)
        runtime = await AgentBuilder.build(bound, extension_runtime)
        async with runtime.turn(source.state.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if ("delegate_task" not in caps.registry.names() or caps.scoped
                    or not await check_tool(caps.config, caps.extensions, "delegate_task", deepcopy(args))):
                raise PermissionError("当前权限不允许交付委派结果。")
            with store.claim(child):
                snapshot = await _disk(store.snapshot, child)
                link = subagent.verify_completion(source, snapshot, args)
                child_config = await _disk(session_config, bound, snapshot.header)
                if child_config.execution_stopped() or (not child_config.child_profile and child_config.model != bound.model):
                    raise PermissionError("委派模型已变化或权限已撤销。")
                secrets = (config.api_key, *known_keys(config))
                body = snapshot.state.messages[-1].get("content") or "子会话没有返回正文。"
                saved = link.get("result")
                if saved is None:
                    elapsed = sum(item["elapsed"] for item in snapshot.header["execution_metrics"]
                                  if item["start_step"] >= snapshot.state.turn_start_step)
                    saved = subagent.result_record(snapshot, "done", body, int(elapsed * 1000), secrets)
                if saved["body"] is not None and saved["body"] != redact(body, secrets):
                    raise ValueError("子任务结果与已保存正文不一致。")
                result = subagent.delegation_result(args["task"], redact(child_config.model, secrets), child,
                                           "done", "已完成", saved["body"] or "", profile=child_config.child_profile)
                if saved["body"] is None:
                    result.content = "工具结果已由插件策略隐藏"
                result.meta["delegation_result"] = saved
                result.meta["delegation_turn"] = link["turn"]

            async def save(filtered, *, hidden):
                if "result" not in link:
                    await save_child_result(store, parent, filtered, hidden=hidden)
                elif hidden and saved["body"] is not None:
                    await _disk(store.record_delegation, parent, child, hidden=True)

            filtered = await filter_result(caps.extensions, "delegate_task", result, on_result=save)
            message = {"role": "tool", "tool_call_id": link["call_id"], "content": filtered.to_message()}
            if child_config.execution_stopped():
                raise PermissionError("委派权限已撤销。")
            await _disk(subagent.append_delivery, store, source, args, message, bound.no_progress_limit,
                        direct=link.get("direct", False))
            return True
