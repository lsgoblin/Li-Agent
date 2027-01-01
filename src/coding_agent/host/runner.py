"""在同一轮能力范围内准备模型视图，记录检查点并运行通用循环。"""

from contextlib import aclosing
from copy import deepcopy
from dataclasses import asdict, replace
from inspect import isawaitable
import logging
from time import monotonic

from agent_core.events import EventHook, RunEvent
from agent_core.loop import StreamFn
from agent_core.state import AgentState
from agent_core.tools import ToolRegistry

from coding_agent.core.context import (
    SummaryContext, branch_summary_suffix, prompt_breakdown, sections_match, shorten_latest_tool_results,
)
from coding_agent.host.convergence import Convergence, delivery_hint
from coding_agent.host.disk import run_disk as _disk
from coding_agent.host.session.export import redact
from coding_agent.host.extensions import can_borrow_extensions, format_extension_diagnostic, sources_current
from coding_agent.host.images import model_view, require_image_support, to_wire_messages
from coding_agent.host.metrics import measured_stream
from coding_agent.host.session.store import SessionStore
from coding_agent.core.skills import format_diagnostic
from coding_agent.host.events import PluginEvents
from coding_agent.host.capabilities import AgentCapabilities
from coding_agent.host.logged_tools import LoggedTools


async def run_turn(
    task: str, store: SessionStore, initial: AgentState, capabilities: AgentCapabilities, *,
    tools: ToolRegistry, raw_stream: StreamFn, plugins: PluginEvents, context: SummaryContext,
    run_loop, on_event: EventHook | None, has_steering, recover_context: bool, branch_summaries,
) -> AgentState:
    config, skill_catalog = capabilities.config, capabilities.catalog
    session_id = initial.session_id
    closed = False
    extensions = capabilities.extensions
    extension_diagnostics = capabilities.diagnostics
    context.restore(initial)
    context.branch_summaries = branch_summaries
    rule_files = ()
    recovered_results: dict[int, dict] = {}
    prompt_sections = ()
    branch_suffix = branch_summary_suffix(context.branch_summaries)
    request_details: dict = {}
    request_usage = None
    pending_sample = None
    logged = LoggedTools(tools, initial, store, capabilities.scope.prepare)
    guarded = plugins.protected or any(r.decisions or "agent_start" in r.hooks for r in extensions._runtimes())
    agent_allowed = None
    model_allowed = None
    prepared = None

    async def start_agent():
        nonlocal agent_allowed
        logged.check_ready()
        if agent_allowed is None:
            agent_allowed = False
            agent_allowed = await plugins.start() if guarded else True
        return agent_allowed

    async def begin_tools(state):
        nonlocal prepared, model_allowed
        prepared = model_allowed = None
        if not await start_agent():
            raise PermissionError("插件拒绝启动")
        await logged.begin(state)

    convergence = Convergence() if config.convergence_hints else None

    async def prepare_messages(messages, schemas):
        nonlocal request_details, prompt_sections, rule_files, prepared, model_allowed
        prepared = model_allowed = None
        if not await start_agent():
            raise PermissionError("插件拒绝启动")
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
        # 只发送经过宿主预算核验的副本。循环不能在检查后原地改写。
        prepared = deepcopy((view, schemas))
        return view

    started = monotonic()

    async def observe(event: RunEvent):
        nonlocal pending_sample, on_event
        if closed or event.session_id != session_id:
            raise ValueError("循环事件不属于当前会话或轮次已关闭")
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
            await _disk(store.record_execution, session_id, {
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
        if closed or baseline.session_id != session_id:
            raise ValueError("摘要检查点不属于当前会话或轮次已关闭")
        snapshot = replace(baseline)
        context.flush(snapshot, consume=False)
        await _disk(store.append_step, snapshot.session_id, snapshot)

    context.on_progress = save_batch

    async def checkpoint(state: AgentState) -> None:
        nonlocal request_step, baseline
        baseline = state
        request_step = state.step + 1
        context.flush(state)
        await logged.checkpoint(state)

    request_step = initial.step + 1

    async def protected_current():
        from coding_agent.plugin_runtime.interfaces import interface

        for owner in plugins.protected:
            if not await _disk(interface(owner).prompt_current, config, capabilities.preview):
                return False
        return True

    async def checked_stream(messages, schemas):
        # 写入请求记录和预留额度都可能等待。最后一次复核在适配器取到正文前执行。
        if not await protected_current():
            raise PermissionError("项目记忆已变化，请重新组装提示。")
        async with aclosing(raw_stream(messages, schemas)) as response:
            async for event in response:
                yield event

    async def task_stream(messages, schemas):
        nonlocal request_usage, pending_sample, model_allowed, prepared
        logged.check_ready()
        if prepared is None or prepared != (messages, schemas):
            raise PermissionError("发送视图未经宿主核验或已失效")
        if model_allowed is None:
            await before_model_request()
        if not model_allowed:
            raise PermissionError("插件拒绝模型请求")
        model_allowed = None
        messages, schemas = prepared
        request_usage = pending_sample = None
        context.clear_sample()
        if await _disk(config.execution_stopped):
            raise PermissionError("宿主已停用模型请求。")
        require_image_support(messages, model=config.model, supported=config.image_input_supported)
        await _disk(store.record_request, session_id, {"step": request_step, **request_details})
        if extensions.active and not await _disk(sources_current, extensions):
            raise PermissionError("扩展入口已变化，请重新加载。")
        stream = checked_stream if plugins.protected else raw_stream
        response = measured_stream(stream, to_wire_messages(messages), schemas, store=store,
                                   session_id=session_id, config=config, purpose="main")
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
        prepared = None

    async def before_model_request():
        nonlocal model_allowed
        if model_allowed is not None:
            return model_allowed
        model_allowed = False
        if not await start_agent() or prepared is None:
            return False
        if not guarded:
            model_allowed = True
            return True
        if not await plugins.allow("before_model_request", purpose="main"):
            return False
        # 同一轮可能多次发送已组装的提示。另一会话合并或遗忘后，旧正文不能再发。
        model_allowed = not plugins.protected or await protected_current()
        return model_allowed

    options = {"has_steering": has_steering} if has_steering is not None else {}
    if guarded:
        options.update(before_agent_start=start_agent,
                       before_model_request=before_model_request,
                       prepare_tool=logged.prepare)
    try:
        state = await run_loop(
            task,
            stream=task_stream,
            tools=tools,
            max_steps=config.max_steps,
            max_retries=config.model_max_retries,
            no_progress_limit=config.no_progress_limit,
            prepare_messages=prepare_messages,
            initial_state=initial,
            on_checkpoint=checkpoint,
            before_tools=begin_tools,
            on_event=observe,
            **options,
        )
        logged.check_return(state)
    finally:
        closed = True
        await logged.close()
    context.flush(state)
    return state
