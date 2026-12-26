"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

from dataclasses import asdict, replace
from functools import partial
from hashlib import sha256
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from pathlib import Path
import asyncio
import logging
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
from agent_core.tools import ToolResult

from .config import Config, valid_provider_url
from .core.safety import project_only
from .plugin_runtime.permissions import check_tool
from .plugin_runtime.events import PluginEvents
from .plugin_runtime.hooks import filter_result
from .core.convergence import Convergence, delivery_hint
from .core.approval import StaleApprovalError
from .core.context import (CompactPolicy, SummaryContext, summarize, should_compact,
                           shorten_latest_tool_results, request_view, branch_summary_suffix, prompt_breakdown, sections_match)
from .core.export import redact
from .core.disk import run_disk as _disk
from .core.extensions import WorkspaceExtensions, can_borrow_extensions, format_extension_diagnostic, sources_current
from .harness.builder import AgentBuilder
from .harness.capabilities import AgentCapabilities
from .harness.runtime import AgentRuntime
from .tools.subagent import DELEGATE_TASK, create_delegate_tool, delegation_result
from .harness.preset import apply_preset, session_binding
from .harness.workspace import bind_workspace, shell_path as _shell_path
from .core.prompt_templates import PROMPT_PREFIX, expand_prompt_input
from .core.skills import expand_skill_input, format_diagnostic
from .core.file_references import FileReferenceError, attach_workspace_files
from .core.images import ImageAttachment, ImageCapabilityError, model_view, require_image_support, to_wire_messages
from .core.session import SessionStore
from .config import ApprovalConfig
from .core.metrics import measured_stream
from .core.security import Security
from .harness import delegation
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
    if config.providers and not endpoint:
        raise ValueError("旧会话未绑定端点，请用 /model 选择并确认历史传输。")
    if model is None:
        if endpoint and config.endpoint_id != endpoint:
            raise ValueError("会话服务商端点或协议已变更，请用 /model 重新确认历史传输。")
        return config
    if model not in config.model_catalog:
        raise ValueError("会话所选模型不在当前配置中，请配置 AGENT_FALLBACK_MODELS 或用户设置 models，再用 /model 重新选择。")
    target = replace(config, model=model)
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
        return await _run_turn(task, store, initial, capabilities, on_event, has_steering,
                               recover_context, choose_child_approval, header["branch_summaries"])


async def _run_turn(task, store, initial, capabilities: AgentCapabilities, on_event, has_steering,
                    recover_context, choose_child_approval, branch_summaries):
    config, skill_catalog = capabilities.config, capabilities.catalog
    tools, extensions = capabilities.registry, capabilities.extensions
    capabilities.scope.security = Security(store, initial.session_id, config)
    extension_diagnostics = capabilities.diagnostics
    plugins = PluginEvents(extensions, config, initial, protected=capabilities.protected)
    raw_stream = _configured_stream(config)

    context = _summary_context(config, store, plugins, enabled=config.use_summary)
    context.restore(initial)
    context.branch_summaries = branch_summaries
    if choose_child_approval is not None and DELEGATE_TASK.name in tools.names():
        async def dispatch_child(*, task, on_update):
            return await _delegate_task(task, config=config, store=store, parent=initial.session_id,
                                        skill_catalog=skill_catalog, policy=delegation.capture(config, tools.names()),
                                        choose_approval=choose_child_approval, on_update=on_update)

        delegate = tools.get(DELEGATE_TASK.name)
        delegate.execute = capabilities.scope.bind(create_delegate_tool(dispatch_child).execute, delegate.name)
    rule_files = ()
    recovered_results: dict[int, dict] = {}
    prompt_sections = ()
    branch_suffix = branch_summary_suffix(context.branch_summaries)
    request_details: dict = {}
    request_usage = None
    pending_sample = None

    convergence = Convergence() if config.convergence_hints else None

    async def prepare_messages(messages, schemas):
        nonlocal request_details, prompt_sections, rule_files
        messages = model_view(messages, supported=config.image_input_supported)
        if not context.system_prompt:
            context.system_prompt, prompt_sections, rule_files = await _disk(lambda: capabilities.prompt)
        view = None
        if not recovered_results:
            try:
                view = await context(messages, schemas)
            except OverflowError:
                if not recover_context or len(messages) != len(initial.messages):
                    raise
                recovered_results.update(shorten_latest_tool_results(messages))
                if not recovered_results:
                    raise
        if view is None:
            view = await context(
                [recovered_results.get(i, message) for i, message in enumerate(messages)], schemas,
            )
        # 扩展只变换发送视图副本；预算、角色与工具配对校验失败时保留原视图。
        if extensions.active and not await _disk(sources_current, extensions):
            raise PermissionError("扩展入口已变化，请重新加载。")
        if not extensions.active or await _disk(can_borrow_extensions, extensions, config):
            view = await extensions.transform(view, budget=config.input_token_budget, tools=schemas,
                                              policy=context.main_policy)
        input_estimate, estimate_source = await context.main_policy.calculate(
            context.main_policy.estimate_with_source, view, schemas,
        )
        if input_estimate > config.input_token_budget:
            raise OverflowError("扩展变换后的发送视图超出输入预算。")
        repeated = convergence.update(messages) if convergence else None
        # 达到步数上限时尚未发送最后的结果。失败请求续跑则需复用同一提示视图。
        after_cap = initial.stop_reason == "max_steps" and baseline.step == initial.step
        hint = delivery_hint(baseline.step - baseline.turn_start_step, config.max_steps, messages,
                             include_tool_hints=not after_cap) or repeated
        if hint and view and view[-1]["role"] == "tool":
            candidate = [*view[:-1], {**view[-1], "content": view[-1]["content"] + "\n\n" + hint}]
            estimate, source = await context.main_policy.calculate(
                context.main_policy.estimate_with_source, candidate, schemas,
            )
            if estimate <= config.input_token_budget:
                view, input_estimate, estimate_source = candidate, estimate, source
        request_details = {
            "model": redact(config.model, (config.api_key,)), "message_count": len(view),
            "context_trace": {**context.trace, "sent_source": estimate_source,
                              "sections_matched": sections_match(view, prompt_sections), "recovered": bool(recovered_results)},
            "input_estimate": input_estimate, "input_budget": config.input_token_budget,
            "max_output_tokens": config.max_output_tokens, "max_steps": config.max_steps,
            "budget_sources": {field: redact(source, (config.api_key,))
                               for field, source in config.budget_sources.items()},
            "context_breakdown": prompt_breakdown(view, schemas, prompt_sections, input_estimate,
                                                  summary=context.summary, branch_suffix=branch_suffix,
                                                  calibrated=context.main_policy.calibrated),
        }
        if config.output_token_reserve is not None:
            request_details["output_token_reserve"] = config.output_token_reserve
        return view

    started = monotonic()

    async def observe(event: RunEvent):
        nonlocal pending_sample, on_event
        # 核心循环确认响应与工具调用有效后才发出 message_end。
        if event.kind == "message_end" and pending_sample is not None:
            context.observe_request(*pending_sample)
            pending_sample = None
        if event.kind == "run_start":
            event = replace(event, data={**event.data, "model": redact(config.model, (config.api_key,))})
        if event.kind == "turn_start":
            event = replace(event, data={**event.data, "request": {"step": event.step, **request_details}})
        if event.kind in ("message_end", "turn_end"):
            event = replace(event, data={**event.data, "request_usage": request_usage})
        if event.kind == "turn_start" and event.step == initial.step + 1:
            event = replace(event, data={**event.data, "rule_files": rule_files,
                "skill_diagnostics": tuple(format_diagnostic(d) for d in skill_catalog.diagnostics),
                "extension_diagnostics": tuple(format_extension_diagnostic(d) for d in extension_diagnostics)})
        if event.kind == "run_end" and not initial.finished:
            await _disk(store.record_execution, initial.session_id, {
                "elapsed": max(0.0, monotonic() - started),
                "tokens_in": event.data["tokens_in"] - initial.tokens_in,
                "tokens_out": event.data["tokens_out"] - initial.tokens_out,
                "start_step": initial.step, "end_step": event.step,
                "stop_reason": event.data["stop_reason"],
            })
        await plugins.observe(event)
        if on_event is not None:
            try:
                result = on_event(event)
                if isawaitable(result):
                    await result
            except (Exception, SystemExit) as exc:
                # 显示失败不能关闭宿主计量、插件事件或授权检查。
                on_event = None
                logging.getLogger(__name__).warning("运行事件回调已停用：%s", type(exc).__name__)

    # 首次请求前以加载的状态为基准，此后以最近一次主循环快照为基准。
    # 分批保存不消耗待合并用量，主循环仍在正常 checkpoint 中只合并一次。
    baseline = initial

    async def save_batch():
        snapshot = replace(baseline)
        context.flush(snapshot, consume=False)
        await _disk(store.append_step, snapshot.session_id, snapshot)

    context.on_progress = save_batch

    async def checkpoint(state: AgentState) -> None:
        nonlocal request_step, baseline
        baseline = state
        request_step = state.step + 1
        context.flush(state)
        await _disk(store.append_step, state.session_id, state)

    async def before_tools(state: AgentState) -> None:
        await _disk(store.begin_tools, state.session_id, state)

    request_step = initial.step + 1

    async def task_stream(messages, schemas):
        nonlocal request_usage, pending_sample
        request_usage = pending_sample = None
        context.clear_sample()
        if await _disk(config.execution_stopped):
            raise PermissionError("宿主已停用模型请求。")
        require_image_support(messages, model=config.model, supported=config.image_input_supported)
        await _disk(store.record_request, initial.session_id, {"step": request_step, **request_details})
        if extensions.active and not await _disk(sources_current, extensions):
            raise PermissionError("扩展入口已变化，请重新加载。")
        response = measured_stream(raw_stream, to_wire_messages(messages), schemas, store=store,
                                   session_id=initial.session_id, config=config, purpose="main")
        prompt_tokens = None
        usage_events = 0
        finish_reason = None
        try:
            async for event in response:
                if event.kind == "usage":
                    usage_events += 1
                    if event.usage is not None:
                        prompt_tokens = event.usage.prompt_tokens
                        request_usage = asdict(event.usage)
                elif event.kind == "done":
                    finish_reason = event.finish_reason
                yield event
        finally:
            await response.aclose()
        if usage_events != 1 or finish_reason not in ("stop", "tool_calls"):
            prompt_tokens = None
        pending_sample = (messages, schemas, prompt_tokens)

    options = {"has_steering": has_steering} if has_steering is not None else {}
    if plugins.protected or any(r.decisions or "agent_start" in r.hooks for r in extensions._runtimes()):
        options.update(before_agent_start=plugins.start,
                       before_model_request=partial(plugins.allow, "before_model_request", purpose="main"),
                       prepare_tool=capabilities.scope.prepare)
    state = await run(
        task,
        stream=task_stream,
        tools=tools,
        max_steps=config.max_steps,
        max_retries=config.model_max_retries,
        no_progress_limit=config.no_progress_limit,
        prepare_messages=prepare_messages,
        initial_state=initial,
        on_checkpoint=checkpoint,
        before_tools=before_tools,
        on_event=observe,
        **options,
    )
    context.flush(state)
    return state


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
    choose_child_approval: ChildApproval | None = None,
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
        options = {"choose_child_approval": choose_child_approval} if choose_child_approval is not None else {}
        config = await _disk(bind_workspace, config, request["workspace"])
        return await _execute(task, config, store, initial,
                              on_event=on_event, extension_runtime=extension_runtime, **options)


async def _delegate_task(task: str, *, config: Config, store: SessionStore, parent: str, skill_catalog,
                         policy: dict, choose_approval: ChildApproval,
                         on_update: Callable[[ToolResult], Awaitable[None]]) -> ToolResult:
    config = delegation.restore(config, {"delegated_from": parent, "delegation_scope": policy})
    if config.execution_stopped():
        return ToolResult(False, "宿主已停用委派")
    child_id = None
    model = redact(config.model, (config.api_key,))

    def report(status: str, label: str, detail: str = "") -> ToolResult:
        return delegation_result(task, model, child_id, status, label, detail)

    def create_session() -> None:
        nonlocal child_id
        child_id = store.new_session(task, workspace=config.workspace, initial_model=config.model,
                                     endpoint_id=config.endpoint_id,
                                     delegated_from=parent, delegation_scope=policy, preset=session_binding(config))

    async def run_child() -> AgentState:
        await _disk(create_session)
        with store.claim(child_id):
            await on_update(report("running", "运行中"))
            snapshot = await _disk(store.snapshot, child_id)
            child = await AgentBuilder.build(config, catalog=skill_catalog)
            state = await _execute(task, config, store, snapshot.load(), runtime=child, header=snapshot.header)
        while state.stop_reason == "requires_approval":
            details = await approval_details(child_id, config, store=store)
            await on_update(report("waiting_approval", "等待审批"))
            choice = await choose_approval(child_id, details)
            if choice is None:
                break
            if choice not in ("approve", "reject"):
                raise ValueError("子任务审批决定无效。")
            try:
                await on_update(report("running", "运行中"))
                state = await decide_approval(child_id, details["token"], choice, config, store=store)
            except StaleApprovalError:
                continue
        return state

    def save_stop() -> str:
        if child_id is None:
            return ""
        with store.claim(child_id):
            state = store.load(child_id, allow_pending=True)
            if state.stop_reason == "interrupted_tools":
                return "子会话有未决工具，请核对工作区，禁止自动重放。"
            if state.stop_reason in ("", "requires_approval"):
                state.stop_reason = "cancelled"
                store.append_step(child_id, state)
        return ""

    from .tools.subagent.delegate import supervise
    return await supervise(run_child, save_stop, report, on_update, DELEGATION_TIMEOUT)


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
