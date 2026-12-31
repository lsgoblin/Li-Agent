"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from hashlib import sha256
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, nullcontext
from pathlib import Path
import asyncio
import os
from inspect import isawaitable
from time import monotonic
from uuid import uuid4
from urllib.parse import urlsplit
import json
from copy import deepcopy

from agent_ai.tokenization import FLASH, FlashCounter
from agent_ai.catalog import probe_efforts
from agent_ai.native import history, stream_native
from agent_ai.openai_compatible import stream_chat
from agent_ai.responses import response_input, stream_responses
from agent_core.loop import run
from agent_core.events import EventHook, RunEvent
from agent_core.state import AgentState, PROTECTED_STOPS
from agent_core.tools import ToolPersistenceError, ToolResult, current_tool_call_id

from .config import Config, valid_provider_url
from .core.safety import project_only
from .plugin_runtime.permissions import READ_ONLY, check_tool
from .plugin_runtime.events import PluginEvents
from .plugin_runtime.hooks import filter_result
from .core.approval import StaleApprovalError
from .core.context import CompactPolicy, SummaryContext, summarize, should_compact, request_view
from .core.export import known_keys, redact
from .core.disk import run_disk as _disk
from .core.extensions import WorkspaceExtensions, can_borrow_extensions, sources_current
from .core.delegation_log import first_options, group_delivery
from .features import agents, subagent
from .features.subagent import DelegationUpdate, run_delegation
from .harness.builder import AgentBuilder
from .harness.capabilities import AgentCapabilities
from .harness.runtime import AgentRuntime
from .harness.runner import run_turn
from .tools.subagent import delegation_result
from .harness.preset import apply_preset, session_binding
from .harness.workspace import bind_workspace, shell_path as _shell_path
from .core.prompt_templates import PROMPT_PREFIX, expand_prompt_input
from .core.skills import expand_skill_input
from .core.file_references import FileReferenceError, attach_workspace_files
from .core.images import ImageAttachment, ImageCapabilityError, model_view, require_image_support, to_wire_messages
from .core.session import SessionStore
from .config import ApprovalConfig
from .core.metrics import measured_stream
from .core.security import Security, security_report
from .harness import delegation, subagent_roles
from .core.shell.execution import execute as execute_bash
from .core.shell.local_bash import resolve_bash
from .core.shell.bash_options import resolve_context, context_binding


def session_config(config: Config, store: SessionStore, session_id: str) -> Config:
    return _session_config(config, store.snapshot(session_id).header)


def _session_config(config: Config, header: dict) -> Config:
    config = bind_workspace(config, header.get("workspace") or config.workspace)
    config = config.with_session_plan(header.get("plan_mode", False))
    config = apply_preset(config, header.get("preset"))
    config = delegation.restore(config, header)
    model, endpoint = header.get("selected_model"), header.get("endpoint_id")
    if profile := header.get("child_profile"):
        if model != profile["model"] or endpoint != profile["endpoint"]:
            raise ValueError("子会话绑定与模型记录不匹配。")
        return subagent_roles.resolve(config, saved=profile)
    if (header.get("delegated_from") and config.subagent_models is not None
            and (model or config.model) not in config.subagent_models):
        raise ValueError("子会话模型已不在 subagentModels 授权范围。")
    if config.providers and not endpoint:
        raise ValueError("旧会话未绑定端点，请用 /model 选择并确认历史传输。")
    if model is None:
        if endpoint and config.endpoint_id != endpoint:
            raise ValueError("会话服务商端点或协议已变更，请用 /model 重新确认历史传输。")
        return config
    if model not in config.model_catalog:
        raise ValueError("会话所选模型不在当前配置中，请配置 AGENT_FALLBACK_MODELS 或用户设置 models，再用 /model 重新选择。")
    # 旧单端点的默认模型可能只存在于 config.model。父级切换后仍需从目录核对子模型。
    target = replace(config, model=model, fallback_models=tuple(dict.fromkeys((config.model, *config.fallback_models))))
    if endpoint and target.endpoint_id != endpoint:
        raise ValueError("会话服务商端点或协议已变更，请用 /model 重新确认历史传输。")
    return target


async def switch_model(session_id: str, model: str, config: Config, *, store: SessionStore | None = None, confirm_history=False) -> None:
    if model not in config.model_catalog:
        raise ValueError("模型未配置，请用 /model 查看可选名称。")
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        target = replace(config, model=model)
        _, previous = await _disk(store.selection, session_id)
        if previous or config.providers:
            state = await _disk(store.load, session_id)
            _check_session_images(state, target)
            view = model_view(state.messages, supported=target.image_input_supported)
            try:
                if target.protocol == "responses":
                    response_input(to_wire_messages(view), target.endpoint_id + "/" + target.wire_model)
                else:
                    history(to_wire_messages(view), target.protocol, target.endpoint_id + "/" + target.wire_model)
            except (ValueError, TypeError, AttributeError, KeyError):
                raise ValueError("历史工具调用不兼容，无法切换。") from None
            if previous != target.endpoint_id and confirm_history is not True:
                destination = urlsplit(target.base_url).hostname
                raise ValueError(f"后续请求会将历史、工具结果及兼容图片发送给 {model}（{destination}）。"
                                 f"确认请执行 /model {model} --confirm-history")
        await _disk(store.select_model, session_id, model, target.endpoint_id)


ChildApproval = Callable[[str, dict], Awaitable[str | None]]
DELEGATION_TIMEOUT = 180
def _context_policy(config: Config) -> CompactPolicy:
    directory = os.getenv("AGENT_DEEPSEEK_TOKENIZER_DIR", "").strip()
    counter = FlashCounter(Path(directory), config.reasoning_effort) if directory and config.model == FLASH else None
    return CompactPolicy(config.input_token_budget, model=config.model, counter=counter,
                         endpoint_digest=sha256(repr((config.base_url, config.reasoning_effort)).encode()).digest())


def _check_session_images(state, config):
    supported = config.image_input_supported
    require_image_support(model_view(state.messages, supported=supported), model=config.model, supported=supported)


def _configured_stream(config: Config):
    if config.protocol not in ("openai", "responses"):
        return partial(stream_native, protocol=config.protocol, api_key=config.api_key,
                       base_url=config.base_url, model=config.wire_model, max_tokens=config.max_output_tokens,
                       scope=config.endpoint_id + "/" + config.wire_model)
    level = config.reasoning_effort
    options = {"reasoning_effort": level} if level is not None else {}
    adapter = stream_responses if config.protocol == "responses" else stream_chat
    if config.protocol == "responses":
        options["scope"] = config.endpoint_id + "/" + config.wire_model
    return partial(adapter, api_key=config.api_key, base_url=config.base_url,
                   model=config.wire_model, max_tokens=config.max_output_tokens, **options)


def _summary_stream(config, store, plugins, purpose="summary"):
    raw = _configured_stream(config)

    async def request(messages, schemas):
        if not await plugins.allow("before_model_request", purpose=purpose):
            raise PermissionError("插件策略拒绝摘要请求")
        response = measured_stream(raw, messages, schemas, store=store, config=config,
                                   session_id=plugins.event.session_id, purpose=purpose)
        try:
            async for event in response:
                yield event
        finally:
            await response.aclose()
        await plugins.emit("after_model_response", purpose=purpose)

    return request


def _summary_context(config, store, plugins, *, enabled=True):
    context = SummaryContext(_context_policy(config), _summary_stream(config, store, plugins), enabled=enabled)
    context.before_compaction = plugins.before_compaction
    context.after_compaction = plugins.after_compaction
    return context


async def _execute(
    task: str, config: Config, store: SessionStore, initial: AgentState, *,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    runtime: AgentRuntime | None = None, recover_context: bool = False,
    extension_runtime: WorkspaceExtensions | None = None,
    prepared_tools: AgentCapabilities | None = None,
    choose_child_approval: ChildApproval | None = None,
    header: dict | None = None,
) -> AgentState:
    if header is None:
        header = (await _disk(store.snapshot, initial.session_id)).header
    if runtime is None:
        config = await _disk(_session_config, config, header)
    _check_session_images(initial, config)
    delegated = bool(header.get("delegated_from"))
    if delegated:
        choose_child_approval = None
    if prepared_tools is None:
        runtime = runtime or await AgentBuilder.build(config, extension_runtime)
        turn = runtime.turn(initial.messages, delegated=delegated, delegation=choose_child_approval is not None,
                            mcp_calls=header.get("mcp_calls"))
    else:
        turn = nullcontext(prepared_tools)
    async with turn as capabilities:
        config = capabilities.config
        plugins = PluginEvents(capabilities.extensions, config, initial, protected=capabilities.protected)
        dispatch = None
        if choose_child_approval is not None:
            dispatch = partial(
                _delegate_task, config=config, store=store, parent=initial.session_id,
                skill_catalog=capabilities.catalog, policy=delegation.capture(config, capabilities.registry.names()),
                choose_approval=choose_child_approval,
            )
        tools = capabilities.execution_tools(
            Security(store, initial.session_id, config), dispatch_child=dispatch,
            on_child_result=partial(_save_child_result, store, initial.session_id),
        )
        return await run_turn(
            task, store, initial, capabilities, tools=tools, run_loop=run, raw_stream=_configured_stream(config),
            plugins=plugins, context=_summary_context(config, store, plugins, enabled=config.use_summary),
            on_event=on_event, has_steering=has_steering, recover_context=recover_context,
            branch_summaries=header["branch_summaries"],
        )


async def _approval_plan(store, session_id, config):
    state = await _disk(store.load, session_id)
    marker = next((m for m in reversed(state.messages) if m.get("approval_required")), {})
    if marker.get("approval_contract") == 4:
        return await _disk(store.approval, session_id, None), None, None
    shell = str(await _disk(resolve_bash, _shell_path(config)))
    request = await _disk(store.approval, session_id, shell, check_policy=False)
    mode = config.effective_permissions if isinstance(config, Config) else config.permissions
    context = await resolve_context(request["arguments"]["command"], request["workspace"], config.bash_options, shell,
                              project_only=mode == "workspace-write" or project_only(state.messages))
    binding = context_binding(context, config.bash_options)
    if (mode, config.approval_policy) != ("default", "ask"):
        binding["operations"] += f"/{mode}/{config.approval_policy}"
    return request, context, binding


async def approval_details(session_id: str, config: Config | ApprovalConfig, *, store: SessionStore | None = None) -> dict:
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        request, context, binding = await _approval_plan(store, session_id, config)
        if request["approval_contract"] == 4:
            return request
        details = await _disk(store.approval, session_id, request["shell"], execution_binding=binding)
        import os
        import re
        if request["approval_contract"] not in (3, 5):
            details["legacy_token"] = request["token"]
            details["legacy_review_required"] = True
        details["env_overrides"] = {k: ("[REDACTED]" if re.search("KEY|TOKEN|SECRET|PASSWORD|AUTH|COOKIE", k, re.I) else v)
                                    for k, v in context["env"].items() if os.environ.get(k) != v}
        details["env_overrides"].update({k: "[未传入]" for k in os.environ if k not in context["env"]})
        return details


async def decide_approval(
    session_id: str, token: str, choice: str, config: Config | ApprovalConfig, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, extension_runtime: WorkspaceExtensions | None = None,
    choose_child_approval: ChildApproval | None = None, has_steering: Callable[[], bool] | None = None,
) -> AgentState:
    """只由显式用户入口调用；不放宽普通 resume，也不恢复未决工具。"""
    if choice != "cancel" and isinstance(config, ApprovalConfig):
        raise ValueError("继续执行需要完整运行配置。")
    store = store or SessionStore(config.session_dir)
    async with AsyncExitStack() as scope:
        scope.enter_context(store.claim(session_id))
        pending, context, binding = await _approval_plan(store, session_id, config)
        shell = pending.get("shell")
        name = pending["call"]["function"]["name"]
        mcp = pending["approval_contract"] == 4
        if choice == "approve":
            if config.approval_policy != "ask" or pending["approval_permissions"] != config.effective_permissions:
                raise StaleApprovalError("权限或审批策略已变化，请取消并重新请求。")
            checked = await _disk(store.approval, session_id, shell, execution_binding=binding)
            if token != checked["token"]:
                raise StaleApprovalError("审批标识已变化，请重新查看请求。")
            bound = await _disk(bind_workspace, config, pending["workspace"])
            bound = await _disk(session_config, bound, store, session_id)
            runtime = await AgentBuilder.build(bound, extension_runtime)
            caps = await scope.enter_async_context(runtime.turn(
                [], delegated=bool(bound._delegated_from), discover_mcp=False))
            if (not mcp and name not in caps.registry.names()) or not await check_tool(
                    bound, caps.extensions, name, deepcopy(checked["arguments"])):
                raise ValueError("当前工具权限禁止执行审批请求")
            if mcp:
                from .builtin.mcp.client import prepare_approved
                snapshot = await _disk(store.snapshot, session_id)
                if (snapshot.header.get("delegated_from") or project_only(snapshot.state.messages)
                        or bound.effective_permissions != pending["approval_permissions"]):
                    raise StaleApprovalError("当前会话权限禁止 MCP 调用。")
                service_scope = await scope.enter_async_context(AsyncExitStack())
                dispatch = await prepare_approved(bound, service_scope, checked, snapshot.header["mcp_calls"])
            extension_runtime = caps.extensions
            security = Security(store, session_id, bound)
            approval_scope = await scope.enter_async_context(AsyncExitStack())
            source = name if mcp else "approved_bash"
            reservation = await approval_scope.enter_async_context(security.guard("tool", source))
        request = await _disk(store.choose_approval, session_id, token, shell, choice, execution_binding=binding)
        if choice == "cancel":
            return await _disk(store.load, session_id)
        if choice == "approve":
            args = request["arguments"]
            # Choice is already durably bound; display cannot authorize or replay it.
            run_id, sequence = uuid4().hex, 0
            observer = on_event
            started = monotonic()
            state = await _disk(store.load, session_id, allow_pending=True)
            common = {"tool_call_id": "approved_" + token[:24], "tool_name": name,
                      "arguments": json.dumps(args, ensure_ascii=False), "skipped": False}

            async def notify(kind, **data):
                nonlocal sequence, observer
                sequence += 1
                if extension_runtime.active and can_borrow_extensions(extension_runtime, bound):
                    await extension_runtime.emit(RunEvent(kind, run_id, sequence, session_id, state.step, data))
                if observer is not None:
                    try:
                        value = observer(RunEvent(kind, run_id, sequence, session_id, state.step, deepcopy(data)))
                        if isawaitable(value):
                            await value
                    except Exception:
                        observer = None

            async def update(result):
                await notify("tool_update", **common, result=result, elapsed=monotonic() - started)

            await notify("run_start", tokens_out=state.tokens_out, turn_start_step=state.turn_start_step)
            await notify("tool_start", **common)
            result, saved = None, False
            try:
                bound.check_workspace_binding()
                if bound.execution_stopped():
                    result = ToolResult(False, "宿主已停用工具，审批请求未执行。")
                elif extension_runtime.active and (not can_borrow_extensions(extension_runtime, bound)
                                                   or not await _disk(sources_current, extension_runtime)):
                    result = ToolResult(False, "审批期间扩展授权已失效，未执行命令")
                elif mcp:
                    result = await dispatch()
                    result = await filter_result(extension_runtime, name, result)
                else:
                    from .core.export import known_keys
                    result = await execute_bash(_output_keys=known_keys(bound),
                        **request["execution_arguments"], workspace_root=request["workspace"], shell_path=shell,
                        fallback_encoding=config.bash_fallback_encoding, on_update=update,
                        approved_command=(context["command"], context["cwd"]),
                        options=config.bash_options, _context=context, permissions=bound.effective_permissions,
                        project_only=project_only(state.messages))
                    result = await filter_result(extension_runtime, "bash", result)
                await _disk(store.finish_approval, session_id, token, result.to_message())
                saved = True
            finally:
                await approval_scope.aclose()
                await security.record("tool", source,
                                      ("success" if result.ok else "failure") if saved else "unknown", reservation)
                await notify("tool_end", **common, result=result if saved else None,
                             elapsed=monotonic() - started)
                await notify("run_end", stop_reason="approved" if saved else "interrupted_tools",
                             persisted=saved, finished=False, tokens_in=state.tokens_in,
                             tokens_out=state.tokens_out, interrupted_tools=not saved)

            if mcp:
                await service_scope.aclose()

        initial = await _disk(store.load, session_id)
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        options = _turn_options(has_steering, choose_child_approval)
        config = await _disk(bind_workspace, config, request["workspace"])
        return await _execute(task, config, store, initial,
                              on_event=on_event, extension_runtime=extension_runtime, **options)


async def _save_child_result(store, parent, result, *, hidden):
    record = result.meta.get("delegation_result")
    if record is None:
        return
    if hidden:
        record = result.meta["delegation_result"] = subagent.hide_content(record)
    try:
        await _disk(store.record_delegation, parent, result.meta["child_session_id"], result=record)
    except (OSError, ValueError, RuntimeError):
        raise ToolPersistenceError("无法保存委派结果，请核对未决工具。") from None


def _reuse_child(store, source, snapshot, config):
    if not subagent.reusable(source, snapshot):
        raise ValueError("子会话未正常交付、已被单独追问或不属于当前父会话。")
    sid = snapshot.state.session_id
    first = source.header["delegation_history"].get(sid, [source.header["delegations"][sid]])[0]
    if "group_id" in first:
        group = source.header["delegation_groups"][first["group_id"]]
        item = next(i for i in group["items"] if i["child_session_id"] == snapshot.state.session_id)
        subagent.group_link(source, snapshot, first["group_id"], item, (config.api_key, *known_keys(config)))
    bound = _session_config(config, snapshot.header)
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


async def _delegate_task(task: str, *, child_session_id=None, role=None, model=None,
                         config: Config, store: SessionStore, parent: str, skill_catalog,
                         policy: dict, choose_approval: ChildApproval | None,
                         on_update: Callable[[ToolResult], Awaitable[None]], direct=False,
                         group_member: agents.Member | None = None) -> ToolResult:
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

    def report(update: DelegationUpdate) -> ToolResult:
        result = delegation_result(task, redact(config.model, secrets), child_id, update.status,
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

    def finish(update: DelegationUpdate):
        result = report(replace(update, detail=redact(update.detail, secrets)))
        if child_id:
            saved = subagent.result_record(completed or owned_snapshot(), update.status, update.detail,
                                           control.elapsed_ms, secrets)
            result.meta["delegation_result"] = saved
        return result

    async def notify(update: DelegationUpdate):
        control.status = update.status
        if update.status == "cancelled" and not group_member:
            try:
                result = await _disk(finish, update)
                await _save_child_result(store, parent, result, hidden=True)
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
            config = _reuse_child(store, source, snapshot, config)
        except (ValueError, PermissionError) as exc:
            reuse_error = redact(str(exc), secrets)
            raise
        turn = snapshot.header["delegation_turn"] + 1
        initial = snapshot.load().next_turn(task)
        _check_session_images(initial, config)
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
            state = await _execute(snapshot.header["task"], config, store, initial, runtime=runtime,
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
                await notify(DelegationUpdate("running", "运行中"))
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
            start=start, save_stop=save_stop, notify=notify, timeout=DELEGATION_TIMEOUT, control=control,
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
                     choose_child_approval: ChildApproval, on_update, extension_runtime=None,
                     role=None, model=None) -> ToolResult:
    """手动新建或续聊均经委派工具执行，父模型无需替用户重写要求。"""
    if (child is None and not role) or (child is not None and (role is not None or model is not None)):
        raise ValueError("新建须指定角色，续聊不可更换角色或模型。")
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        if (not source.load().finished or source.header.get("delegated_from")
                or child is not None and child not in source.header["delegations"]):
            raise ValueError("请在已完成的原父会话中指定子会话。")
        bound = await _disk(_session_config, config, source.header)
        runtime = await AgentBuilder.build(bound, extension_runtime)
        proposed = source.state.next_turn(f"/subagents {child or role} {task}")
        async with runtime.turn(proposed.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if caps.scoped or "delegate_task" not in caps.registry.names():
                raise PermissionError("当前权限不允许委派。")
            plugins = PluginEvents(caps.extensions, caps.config, source.state, protected=caps.protected)
            if not await plugins.allow("before_agent_start"):
                raise PermissionError("插件不允许启动委派。")
            dispatch = partial(_delegate_task, config=caps.config, store=store, parent=parent,
                               skill_catalog=caps.catalog, policy=delegation.capture(caps.config, caps.registry.names()),
                               choose_approval=choose_child_approval, direct=True)
            tools = caps.execution_tools(Security(store, parent, caps.config), dispatch_child=dispatch,
                                         on_child_result=partial(_save_child_result, store, parent))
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


def _group_members(group):
    return tuple(agents.Member(group["group_id"], item["item_id"], item["child_session_id"],
                               item["call_id"], group["step"]) for item in group["items"])


def _group_view(store, source, group, secrets, *, active=None, final=False):
    """只采信能和原始子轮对应的父级结果。重开时缺失的成员不能自动排队。"""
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
        if config.execution_stopped(delegation_parent=parent):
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
    if (config.execution_stopped(delegation_parent=parent) or not sources_current(caps.extensions)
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
                     on_update=None, extension_runtime=None):
    """Chat 显式发起一组只读新会话，等待整批交付。"""
    items = deepcopy(items)
    agents.validate_items(items)
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        if (not source.load().finished or source.header.get("delegated_from")
                or source.header.get("imported_from_session_id") or source.header["version"] != 2
                or not all(source.header.get(k) for k in ("workspace", "endpoint_id", "preset"))):
            raise ValueError("请在已完成的原父会话中发起任务组。")
        bound = await _disk(_session_config, config, source.header)
        runtime = await AgentBuilder.build(bound, extension_runtime)
        proposed = source.state.next_turn("/subagents group start " + json.dumps(items, ensure_ascii=False))
        async with runtime.turn(proposed.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if (caps.scoped or "delegate_task" not in caps.registry.names()
                    or bound.execution_stopped(delegation_parent=parent)):
                raise PermissionError("当前权限不允许委派。")
            plugins = PluginEvents(caps.extensions, caps.config, source.state, protected=caps.protected)
            if not await plugins.allow("before_agent_start"):
                raise PermissionError("插件不允许启动委派。")
            return await _run_group(store, source, caps, items, on_update)


async def _run_group(store, source, caps, items, on_update):
    parent = source.state.session_id
    config = caps.config
    secrets = (config.api_key, *known_keys(config))
    policy = delegation.capture(config, caps.registry.names())
    base = delegation.restore(config, {"delegated_from": parent, "delegation_scope": policy})
    group_id, step = uuid4().hex, source.state.step + 1
    bindings, prepared, started = {}, {}, {}

    async def dispatch(**kwargs):
        member = bindings[current_tool_call_id.get()]
        return await _delegate_task(**kwargs, config=config, store=store, parent=parent, policy=policy,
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


async def deliver_group(parent, group_id, config, *, store, extension_runtime=None):
    """只补交已有全部成员证据、仅缺最终快照的组。不能补跑或重建被隐藏的正文。"""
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
        bound = await _disk(_session_config, config, source.header)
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
                child = await _disk(_session_config, bound, snapshot.header)
                args = {"task": item["task"], **first_options(item["profile"])}
                if (child.execution_stopped() or child.effective_permissions != "read-only"
                        or not await check_tool(caps.config, caps.extensions, "delegate_task", args)):
                    raise PermissionError("组成员已撤权，禁止补交。")
                saved = link["result"]
                if saved["body"] is not None:
                    result = delegation_result(item["task"], redact(child.model, secrets), sid, saved["status"],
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


async def deliver_child(parent: str, child: str, config: Config, *, store: SessionStore,
                        extension_runtime: WorkspaceExtensions | None = None) -> bool:
    """显式补交成功结果，不调用模型或重新执行工具。"""
    with store.claim(parent):
        source = await _disk(store.snapshot, parent)
        args = subagent.delivery_request(source, child)
        if args is None:
            return False
        bound = await _disk(_session_config, config, source.header)
        runtime = await AgentBuilder.build(bound, extension_runtime)
        async with runtime.turn(source.state.messages, delegation=True, manual_delegation=True, discover_mcp=False) as caps:
            if ("delegate_task" not in caps.registry.names() or caps.scoped
                    or not await check_tool(caps.config, caps.extensions, "delegate_task", deepcopy(args))):
                raise PermissionError("当前权限不允许交付委派结果。")
            with store.claim(child):
                snapshot = await _disk(store.snapshot, child)
                link = subagent.verify_completion(source, snapshot, args)
                child_config = await _disk(_session_config, bound, snapshot.header)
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
                result = delegation_result(args["task"], redact(child_config.model, secrets), child,
                                           "done", "已完成", saved["body"] or "", profile=child_config.child_profile)
                if saved["body"] is None:
                    result.content = "工具结果已由插件策略隐藏"
                result.meta["delegation_result"] = saved
                result.meta["delegation_turn"] = link["turn"]

            async def save(filtered, *, hidden):
                if "result" not in link:
                    await _save_child_result(store, parent, filtered, hidden=hidden)
                elif hidden and saved["body"] is not None:
                    await _disk(store.record_delegation, parent, child, hidden=True)

            filtered = await filter_result(caps.extensions, "delegate_task", result, on_result=save)
            message = {"role": "tool", "tool_call_id": link["call_id"], "content": filtered.to_message()}
            if child_config.execution_stopped():
                raise PermissionError("委派权限已撤销。")
            await _disk(subagent.append_delivery, store, source, args, message, bound.no_progress_limit,
                        direct=link.get("direct", False))
            return True


def _turn_options(has_steering, choose_child_approval, prepared_tools=None):
    options = {"has_steering": has_steering, "choose_child_approval": choose_child_approval,
               "prepared_tools": prepared_tools}
    return {name: value for name, value in options.items() if value is not None}


async def run_task(
    task: str, config: Config, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    workspace_references: bool = False, images: list[ImageAttachment] | None = None,
    extension_runtime: WorkspaceExtensions | None = None,
    initial_model: str | None = None,
    choose_child_approval: ChildApproval | None = None,
) -> AgentState:
    """创建会话，执行任务并逐步保存。"""
    if initial_model is not None:
        if initial_model not in config.model_catalog or any(char.isspace() for char in initial_model):
            raise ValueError("模型未配置或名称无效。")
        config = replace(config, model=initial_model)
    runtime = await AgentBuilder.build(config, extension_runtime)
    config = runtime.config
    workspace = Path(config.workspace)
    async with _expand_user_input(task, runtime, workspace_references=workspace_references,
                                  delegation=choose_child_approval is not None) as (task, workspace_files, prepared_tools):
        store = store or SessionStore(config.session_dir)
        metadata = {"workspace_files": True} if workspace_files else {}
        if config.plan_mode:
            metadata["plan_mode"] = True
        metadata["endpoint_id"] = config.endpoint_id
        if config.providers:
            metadata["initial_model"] = config.model
        elif initial_model is not None:
            metadata["initial_model"] = initial_model
        image_records = [item.to_record() for item in images] if images else None
        if image_records and not config.image_input_supported:
            raise ImageCapabilityError(
                f"当前模型 {config.model} 未确认支持图片输入；"
                "请设置 AGENT_IMAGE_MODELS、用户模型的 imageInput，或改用支持图片的模型。"
            )
        session_id = await _disk(store.new_session, task, workspace=workspace, images=image_records, preset=session_binding(config), **metadata)
        with store.claim(session_id):
            snapshot = await _disk(store.snapshot, session_id)
            options = _turn_options(has_steering, choose_child_approval, prepared_tools)
            return await _execute(task, config, store, snapshot.load(), header=snapshot.header,
                                  on_event=on_event, runtime=runtime, **options)


@asynccontextmanager
async def _expand_user_input(raw, runtime, history=(), *, workspace_references=False, branch_info=None,
                             delegation: bool = False, delegated: bool = False):
    """展开输入，并在预检与执行之间保留同一次激活得到的工具表。"""
    config, catalog = runtime.config, runtime.catalog
    template = raw.strip().startswith(PROMPT_PREFIX)
    expanded = await (_disk(expand_prompt_input, raw, config) if template else _disk(expand_skill_input, raw, catalog))
    with_files = (await _disk(attach_workspace_files, raw, expanded, config.workspace)
                  if workspace_references and not template else expanded)
    workspace_files = with_files != expanded
    ordinary = not template and with_files == raw
    if ordinary and not config.required_plugins:
        yield with_files, workspace_files, None
        return
    messages = [*history, {"role": "user", "content": with_files}]
    async with runtime.turn(messages, delegation=delegation, delegated=delegated) as prepared:
        if ordinary:
            yield with_files, workspace_files, prepared
            return
        tools = prepared.registry
        system, _, _ = await _disk(lambda: prepared.prompt)
        first = next((m for m in history if m["role"] == "user"), None)
        fixed = [m for m in history if m is first or m["role"] == "system"]
        fixed.append({"role": "user", "content": with_files})
        branches = (await _disk(branch_info))["summaries"] if (workspace_files or template) and branch_info is not None else ()
        view = request_view(fixed, system_prompt=system, branch_summaries=branches)
        policy = _context_policy(config)
        if await policy.calculate(should_compact, view, policy, tools=tools.schemas()):
            if workspace_files:
                raise FileReferenceError("含文件引用的输入超过上下文预算；原始输入未提交，请减少引用内容。")
            if template:
                raise ValueError("提示模板展开超过输入预算；原始输入未提交，请缩短模板或增加预算。")
            raise ValueError("技能展开及目录超过输入预算；原始输入未提交，请缩小技能或增加预算。")
        yield with_files, workspace_files, prepared


async def resume_task(
    session_id: str, config: Config, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    recover_context: bool = False, extension_runtime: WorkspaceExtensions | None = None,
    choose_child_approval: ChildApproval | None = None,
    offer_approval: bool = False,
) -> AgentState:
    """从完整快照续跑；工具状态不确定时拒绝自动恢复。"""
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        if header.get("navigation_pending"):
            raise ValueError("历史节点等待新的继续要求，请用 chat 打开，不能 resume。")
        if header.get("draft_prompt") is not None:
            raise ValueError("分支原文尚待编辑提交，请用 chat 打开后提交，不能 resume。")
        initial = snapshot.load()
        if (header.get("group_member") and header["delegation_call"] == header["group_call"]
                and not initial.finished):
            raise ValueError("未完成的组成员只能通过父会话核对，禁止单独重放。")
        if recover_context and initial.stop_reason != "context_overflow":
            raise ValueError(f"仅可恢复 context_overflow 会话；当前状态：{initial.stop_reason or 'ready'}。")
        workspace = header.get("workspace")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能自动恢复。")
        if offer_approval and initial.stop_reason == "requires_approval":
            # 交还 CLI 展示绑定请求，禁止直接将暂停快照送入模型循环。
            return initial
        if initial.stop_reason in PROTECTED_STOPS:
            raise ValueError(f"当前停止原因禁止自动恢复：{initial.stop_reason}。")
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        options = _turn_options(has_steering, choose_child_approval)
        config = await _disk(bind_workspace, config, workspace)
        return await _execute(task, config, store, initial,
                              on_event=on_event, recover_context=recover_context, header=header,
                              extension_runtime=extension_runtime, **options)


async def submit_turn(
    session_id: str, prompt: str, config: Config, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    steering: bool = False, on_user_saved: Callable[[], None] | None = None,
    workspace_references: bool = False, images: list[ImageAttachment] | None = None,
    extension_runtime: WorkspaceExtensions | None = None,
    choose_child_approval: ChildApproval | None = None,
) -> AgentState:
    """保存正常追问或待编辑分支的原文修改后执行；不等同于恢复。"""
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        initial = snapshot.load()
        workspace = header.get("workspace")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能追加要求。")
        config = await _disk(bind_workspace, config, workspace)
        config = await _disk(_session_config, config, header)
        runtime = await AgentBuilder.build(config, extension_runtime)
        draft = header.get("draft_prompt") is not None
        history = initial.messages[:-1] if draft else initial.messages
        delegated = bool(header.get("delegated_from"))
        if delegated:
            choose_child_approval = None
        async with _expand_user_input(
            prompt, runtime, history, workspace_references=workspace_references,
            branch_info=snapshot.branch_info, delegated=delegated,
            delegation=choose_child_approval is not None,
        ) as (prompt, workspace_files, prepared_tools):
            metadata = {"workspace_files": True} if workspace_files else {}
            image_records = [item.to_record() for item in images] if images else None
            if image_records:
                metadata["images"] = image_records
            if draft:
                if steering or not isinstance(prompt, str) or not prompt.strip():
                    raise ValueError("分支原文需要非空的普通提交。")
                if image_records:
                    raise ValueError("分支原文待编辑时暂不支持附带图片；请先提交原文或清空待发送图片。")
                initial = replace(initial, messages=[*history, {"role": "user", "content": prompt, **metadata}])
            else:
                navigation = header.get("navigation_pending")
                initial = initial.steer(prompt) if steering or navigation else initial.next_turn(prompt)
                initial.messages[-1].update(metadata)
            # 在写入新轮之前复查实际请求模型；无能力时不落盘、不消费待处理输入。
            _check_session_images(initial, config)
            try:
                if draft:
                    await _disk(store.submit_draft, session_id, prompt, **metadata)
                else:
                    await _disk(store.append_step, session_id, initial)
            except BaseException:
                # 取消或刷盘错误发生时，新消息也可能已完整落盘。
                try:
                    saved = await _disk(store.load, session_id)
                except (OSError, ValueError, RuntimeError):
                    saved = None
                if saved == initial and on_user_saved is not None:
                    on_user_saved()
                raise
            if on_user_saved is not None:
                on_user_saved()
            task = next(m["content"] for m in initial.messages if m["role"] == "user")
            options = _turn_options(has_steering, choose_child_approval, prepared_tools)
            return await _execute(task, config, store, initial,
                                  on_event=on_event, runtime=runtime, **options)


@asynccontextmanager
async def _model_turn(config, state, header, extensions, delegation):
    runtime = await AgentBuilder.build(config, extensions)
    delegated = bool(header.get("delegated_from"))
    async with runtime.turn(state.messages, delegation=delegation, delegated=delegated, discover_mcp=False) as caps:
        yield caps, PluginEvents(caps.extensions, caps.config, state, protected=caps.protected)


async def refresh_efforts(config, store, session_id, extensions):
    """Validate the selected model without sending the session to the provider."""
    with store.claim(session_id) if session_id else nullcontext():
        if session_id:
            snapshot = await _disk(store.snapshot, session_id)
            header, state = snapshot.header, snapshot.load()
            if state.stop_reason in PROTECTED_STOPS:
                raise ValueError(f"当前停止原因禁止探测：{state.stop_reason}。")
            bound = await _disk(_session_config, config, header)
            if bound.model != config.model or bound.endpoint_id != config.endpoint_id:
                raise ValueError("当前模型已变化，请重新查看 /model。")
            config = bound
        else:
            state, header = AgentState(), {}
        if config.protocol not in ("openai", "responses") or not valid_provider_url(config.base_url):
            raise ValueError("当前协议或地址不支持刷新推理档位。")
        security = Security(store, session_id, config)
        if security.enabled and not session_id:
            raise ValueError("启用了会话预算或审计，请先打开会话再刷新档位。")
        async with _model_turn(config, state, header, extensions, False) as (_, plugins):
            if not await plugins.allow("before_model_request", purpose="effort"):
                raise PermissionError("宿主或插件拒绝刷新推理档位。")
            async with security.guard("model", "effort") as request:
                phase = "unknown"
                try:
                    async with asyncio.timeout(10):
                        levels = await probe_efforts(config.protocol, config.base_url, config.api_key, config.wire_model)
                    phase = "success"
                    return levels
                except TimeoutError:
                    raise ValueError("刷新推理档位超时。") from None
                finally:
                    await security.record("model", "effort", phase, request)


class CompactSummaryBudgetError(ValueError):
    """手动压缩的摘要请求超出输入预算。"""


async def compact_session(
    session_id: str, config: Config, *, focus: str = "", store: SessionStore | None = None,
    extension_runtime: WorkspaceExtensions | None = None, delegation: bool = False,
) -> AgentState:
    """在会话锁内生成并保存摘要，沿用原始历史和停止原因。"""
    if not isinstance(focus, str) or len(focus) > 4000:
        raise ValueError("保留重点须为最多 4000 个字符的文本。")
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        if header.get("navigation_pending"):
            raise ValueError("历史节点等待新的继续要求，不能 compact。")
        if header.get("draft_prompt") is not None:
            raise ValueError("分支原文尚待编辑提交，不能 compact。")
        config = await _disk(_session_config, config, header)
        state = snapshot.load()
        if state.stop_reason in PROTECTED_STOPS:
            raise ValueError(f"当前停止原因禁止压缩：{state.stop_reason}。")
        workspace = header.get("workspace")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定。")
        config = await _disk(bind_workspace, config, workspace)
        async with _model_turn(config, state, header, extension_runtime, delegation) as (caps, plugins):
            context = _summary_context(config, store, plugins)
            context.restore(state)
            context.branch_summaries = header["branch_summaries"]
            context.system_prompt, _, _ = await _disk(lambda: caps.prompt)

            async def save_batch():
                context.flush(state)
                await _disk(store.append_step, session_id, state)

            context.on_progress = save_batch
            try:
                await context.manual(state.messages, caps.registry.schemas(), focus=focus)
            except OverflowError as exc:
                raise CompactSummaryBudgetError(str(exc)) from exc
        return state


async def summarize_branch(
    session_id: str, config: Config, *, store: SessionStore | None = None, leaving: str | None = None,
    extension_runtime: WorkspaceExtensions | None = None, delegation: bool = False,
) -> dict:
    """为分叉或显式切换的目标保存摘要，不驱动主循环或消费原文。"""
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        config = await _disk(_session_config, config, header)
        workspace = header.get("workspace")
        if workspace is None:
            raise ValueError("会话缺少有效工作区绑定。")
        config = await _disk(bind_workspace, config, workspace)
        info = snapshot.branch_info()
        state = snapshot.load()
        if not state.finished and header.get("draft_prompt") is None and not header.get("navigation_pending"):
            raise ValueError("当前状态不能生成分支摘要。")
        if leaving is None:
            if not info["source"] or (info["result"] and info["result"]["text"]):
                raise ValueError("当前会话没有待生成的分支摘要。")
            plan = info["source"]
        else:
            plan, source = await _disk(store.switch_summary_source, leaving, session_id, state.messages)
            if not source:
                return {"text": "", "error": ""}
            existing = next((item for item in info["summaries"] if item["source"] == plan), None)
            if existing is not None:
                return existing
        item = {"source": plan, "text": "", "error": "", "model": redact(config.model, (config.api_key,)),
                "tokens_in": 0, "tokens_out": 0, "usage_known": False}

        def usage_reported(usage):
            item.update(tokens_in=usage.prompt_tokens, tokens_out=usage.completion_tokens, usage_known=True)

        try:
            if leaving is None:
                source = await _disk(store.branch_source, session_id)
            policy = _context_policy(config)
            if not source:
                item.update(error="no_new_history", usage_known=True)
            else:
                async with _model_turn(config, state, header, extension_runtime, delegation) as (caps, plugins):
                    result = await summarize(source, policy, stream=_summary_stream(
                        config, store, plugins, "branch_summary"), on_usage=usage_reported)
                    item.update(text=result.text, error=result.error)
                    if result.text:
                        context = SummaryContext(policy, None, enabled=False)
                        context.restore(state)
                        context.branch_summaries = (
                            [*info["summaries"], item] if leaving is None
                            else store.with_switch_summary(info["summaries"], item)
                        )
                        context.system_prompt, _, _ = await _disk(lambda: caps.prompt)
                        # 复用实际发送视图和预算检查，不调用摘要或任务模型。
                        await context(state.messages, caps.registry.schemas())
        except asyncio.CancelledError:
            item.update(text="", error="cancelled")
            await _disk(store.save_branch_summary, session_id, item, switching=leaving is not None)
            raise
        except OverflowError:
            error = "summary_context_overflow" if item["text"] else "summary_request_overflow"
            item.update(text="", error=error)
        except Exception as exc:
            item.update(text="", error=f"summary_error:{type(exc).__name__}")
        await _disk(store.save_branch_summary, session_id, item, switching=leaving is not None)
        return item
