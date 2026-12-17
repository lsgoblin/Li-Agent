"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import partial
from hashlib import sha256
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import os
from inspect import isawaitable
from time import monotonic
from uuid import uuid4
import json
from copy import deepcopy

from agent_ai.tokenization import FLASH, FlashCounter
from agent_ai.openai_compatible import stream_chat
from agent_core.loop import run
from agent_core.events import EventHook, RunEvent
from agent_core.state import AgentState
from agent_core.tools import Tool, ToolRegistry, ToolResult

from .config import Config
from .core.safety import project_only
from .core.convergence import Convergence
from .core.approval import StaleApprovalError
from .core.context import (CompactPolicy, SummaryContext, summarize, should_compact,
                           shorten_latest_tool_results, request_view, branch_summary_suffix, prompt_breakdown)
from .core.export import redact
from .core.disk import run_disk as _disk
from .core.extensions import ExtensionDiagnostic, WorkspaceExtensions, format_extension_diagnostic, load_workspace_extensions
from .core.builtin_commands import COMMAND_NAMES
from .core.prompt import build_prompt_sections, build_system_prompt
from .core.prompt_templates import PROMPT_PREFIX, expand_prompt_input
from .core.skills import discover_skills, expand_skill_input, format_diagnostic
from .core.file_references import FileReferenceError, attach_workspace_files
from .core.images import ImageAttachment, ImageCapabilityError, require_image_support, to_wire_messages
from .core.session import SessionStore
from .config import ApprovalConfig
from .core.metrics import measured_stream
from .core.tools import build_default_registry
from .core.tools.bash import execute as execute_bash, resolve_bash
from .core.tools.bash_options import resolve_context, context_binding


def session_config(config: Config, store: SessionStore, session_id: str) -> Config:
    model = store.selected_model(session_id)
    if model is None:
        return config
    if model not in config.model_catalog:
        raise ValueError("会话所选模型不在当前配置中，请配置 AGENT_FALLBACK_MODELS 或用户设置 models，再用 /model 重新选择。")
    return replace(config, model=model)


async def switch_model(session_id: str, model: str, config: Config, *, store: SessionStore | None = None) -> None:
    if model not in config.model_catalog:
        raise ValueError("模型未配置；请设置 AGENT_FALLBACK_MODELS 或用户设置 models（共用端点和凭据）。")
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        await _disk(store.select_model, session_id, model)


@dataclass(frozen=True)
class _TurnTools:
    registry: ToolRegistry
    extensions: WorkspaceExtensions
    diagnostics: tuple[ExtensionDiagnostic, ...]


ChildApproval = Callable[[str, dict], Awaitable[str | None]]
DELEGATION_TIMEOUT = 180
DELEGATE_TASK = Tool(
    "delegate_task",
    "把一项可独立完成的工作交给当前已配置模型上的子 Agent，等待并使用返回结果继续原任务。"
    "子 Agent 与你共用工作区和工具权限，但会话独立，只收到 task 中的说明。"
    "请明确交付内容、必要上下文及是否只读，一次委派一项。",
    {"type": "object", "properties": {"task": {"type": "string", "description": "完整的子任务说明"}},
     "required": ["task"], "additionalProperties": False},
    supports_updates=True,
)


def _prepare_turn_tools(config: Config, catalog, extensions: WorkspaceExtensions | None,
                        *, delegation: bool = False) -> _TurnTools:
    tools = build_default_registry(
        config.workspace,
        bash_path=_shell_path(config),
        bash_fallback_encoding=config.bash_fallback_encoding, bash_options=config.bash_options,
        discovery_tools=config.discovery_tools,
        skill_catalog=catalog,
    )
    if delegation:
        tools.register(replace(DELEGATE_TASK))
    if extensions is None:
        extensions, diagnostics = load_workspace_extensions(tools, config, reserved_commands=COMMAND_NAMES, activate=True)
    else:
        diagnostics = extensions.add_tools(tools)
    return _TurnTools(tools, extensions, diagnostics)


def _context_policy(config: Config) -> CompactPolicy:
    directory = os.getenv("AGENT_DEEPSEEK_TOKENIZER_DIR", "").strip()
    counter = FlashCounter(Path(directory), config.reasoning_effort) if directory and config.model == FLASH else None
    return CompactPolicy(config.input_token_budget, model=config.model, counter=counter,
                         endpoint_digest=sha256(repr((config.base_url, config.reasoning_effort)).encode()).digest())


def _configured_stream(config: Config):
    level = config.reasoning_effort
    effort = {"reasoning_effort": level} if level is not None else {}
    return partial(stream_chat, api_key=config.api_key, base_url=config.base_url,
                   model=config.model, max_tokens=config.max_output_tokens, **effort)


async def _execute(
    task: str, config: Config, store: SessionStore, initial: AgentState, *,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    skill_catalog=None, recover_context: bool = False,
    extension_runtime: WorkspaceExtensions | None = None,
    prepared_tools: _TurnTools | None = None,
    choose_child_approval: ChildApproval | None = None,
) -> AgentState:
    config = await _disk(session_config, config, store, initial.session_id)
    require_image_support(initial.messages, model=config.model, supported=config.image_input_supported)
    if skill_catalog is None:
        skill_catalog = await _disk(discover_skills, config)
    raw_stream = _configured_stream(config)

    stream = partial(measured_stream, raw_stream, store=store, session_id=initial.session_id, config=config, purpose="summary")

    context = SummaryContext(
        _context_policy(config),
        stream,
        enabled=config.use_summary,
    )
    context.restore(initial)
    context.branch_summaries = (await _disk(store.branch_info, initial.session_id))["summaries"]
    scoped = project_only(initial.messages)
    if scoped or (choose_child_approval is not None and await _disk(store.delegated_from, initial.session_id)):
        choose_child_approval = None
    active_tools = prepared_tools or _prepare_turn_tools(config, skill_catalog, extension_runtime,
                                                        delegation=choose_child_approval is not None)
    tools, extensions, extension_diagnostics = active_tools.registry, active_tools.extensions, active_tools.diagnostics
    if scoped:
        # 仅暴露受路径规则或子进程限制保护的内置工具。
        restricted = ToolRegistry()
        allowed = {"read", "edit", "write", "bash"}
        if config.discovery_tools:
            allowed.update(("find", "ls", "grep"))
        for name in tools.names():
            if name in allowed:
                restricted.register(tools.get(name))
        tools = restricted
        bash = tools.get("bash")
        bash.execute = partial(bash.execute, project_only=True)
    if choose_child_approval is not None:
        tools.get(DELEGATE_TASK.name).execute = partial(
            _delegate_task, config=config, store=store, parent=initial.session_id,
            skill_catalog=skill_catalog, extensions=extensions, choose_approval=choose_child_approval,
        )
    rule_files: tuple[str, ...] = ()
    recovered_results: dict[int, dict] = {}
    prompt_sections: list[tuple[str, str]] = []
    branch_suffix = branch_summary_suffix(context.branch_summaries)
    request_details: dict = {}
    request_usage = None
    pending_sample = None

    convergence = Convergence() if config.convergence_hints else None

    async def prepare_messages(messages, schemas):
        nonlocal rule_files, prompt_sections, request_details
        if not context.system_prompt:
            prompt_sections, rule_files = await _disk(
                build_prompt_sections, Path(config.workspace), tools.names(),
                _shell_path(config), config.input_token_budget,
                skill_catalog,
            )
            if scoped:
                prompt_sections.append(("system", "用户限定仅在工作区内写入。脚本、重定向、缓存、临时文件和清理也必须在工作区内，禁止写入 /tmp。"))
            context.system_prompt = "\n\n".join(text for _, text in prompt_sections)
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
        view = await extensions.transform(view, budget=config.input_token_budget, tools=schemas,
                                          policy=context.main_policy)
        input_estimate, estimate_source = await context.main_policy.calculate(
            context.main_policy.estimate_with_source, view, schemas,
        )
        if input_estimate > config.input_token_budget:
            raise OverflowError("扩展变换后的发送视图超出输入预算。")
        hint = convergence.update(messages) if convergence else None
        if hint and view and view[-1]["role"] == "tool":
            candidate = [*view[:-1], {**view[-1], "content": view[-1]["content"] + "\n\n" + hint}]
            estimate, source = await context.main_policy.calculate(
                context.main_policy.estimate_with_source, candidate, schemas,
            )
            if estimate <= config.input_token_budget:
                view, input_estimate, estimate_source = candidate, estimate, source
        request_details = {
            "model": redact(config.model, (config.api_key,)), "message_count": len(view),
            "context_trace": {**context.trace, "sent_source": estimate_source, "recovered": bool(recovered_results)},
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
        nonlocal pending_sample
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
        await extensions.emit(event)
        if on_event is not None:
            result = on_event(event)
            if isawaitable(result):
                await result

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
        await _disk(store.record_request, initial.session_id, {"step": request_step, **request_details})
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
    try:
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
    finally:
        if extension_runtime is None and prepared_tools is None:
            extensions.cleanup()
    context.flush(state)
    return state


def _shell_path(config):
    return (config.bash_options.shell_path if config.bash_options is not None else None) or config.bash_path


async def _approval_plan(store, session_id, shell, config):
    request = await _disk(store.approval, session_id, shell, check_policy=False)
    state = await _disk(store.load, session_id)
    context = resolve_context(request["arguments"]["command"], request["workspace"], config.bash_options, shell,
                              project_only=project_only(state.messages))
    binding = context_binding(context, config.bash_options)
    return request, context, binding


async def approval_details(session_id: str, config: Config | ApprovalConfig, *, store: SessionStore | None = None) -> dict:
    store = store or SessionStore(config.session_dir)
    with store.claim(session_id):
        shell = str(await _disk(resolve_bash, _shell_path(config)))
        request, context, binding = await _approval_plan(store, session_id, shell, config)
        details = await _disk(store.approval, session_id, shell, execution_binding=binding)
        import os
        import re
        if request["approval_contract"] != 3:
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
    with store.claim(session_id):
        shell = str(await _disk(resolve_bash, _shell_path(config)))
        _, context, binding = await _approval_plan(store, session_id, shell, config)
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
            common = {"tool_call_id": "approved_" + token[:24], "tool_name": "bash",
                      "arguments": json.dumps(args, ensure_ascii=False), "skipped": False}

            async def notify(kind, **data):
                nonlocal sequence, observer
                sequence += 1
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
                result = await execute_bash(**request["execution_arguments"], workspace_root=request["workspace"], shell_path=shell,
                    fallback_encoding=config.bash_fallback_encoding, on_update=update,
                    approved_command=(context["command"], context["cwd"]),
                    options=config.bash_options, _context=context, project_only=project_only(state.messages))
                await _disk(store.finish_approval, session_id, token, result.to_message())
                saved = True
            finally:
                await notify("tool_end", **common, result=result if saved else None,
                             elapsed=monotonic() - started)
                await notify("run_end", stop_reason="approved" if saved else "interrupted_tools",
                             persisted=saved, finished=False, tokens_in=state.tokens_in,
                             tokens_out=state.tokens_out, interrupted_tools=not saved)

        initial = await _disk(store.load, session_id)
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        options = {"choose_child_approval": choose_child_approval} if choose_child_approval is not None else {}
        return await _execute(task, replace(config, workspace=request["workspace"]), store, initial,
                              on_event=on_event, extension_runtime=extension_runtime, **options)


async def _delegate_task(task: str, *, config: Config, store: SessionStore, parent: str, skill_catalog,
                         extensions: WorkspaceExtensions, choose_approval: ChildApproval,
                         on_update: Callable[[ToolResult], Awaitable[None]]) -> ToolResult:
    if not isinstance(task, str) or not task.strip():
        return ToolResult(False, "委派需要非空的子任务说明。")
    child_id = None
    model = redact(config.model, (config.api_key,))

    def report(status: str, label: str, detail: str = "") -> ToolResult:
        heading = f"子 Agent {label} · {model}"
        if child_id is not None:
            heading += f" · 会话 {child_id}"
        meta = {"delegation_status": status, "child_session_id": child_id, "timed_out": status == "timed_out"}
        if status in {"failed", "timed_out"}:
            meta["error_signature"] = f"delegate_task:{status}:{task}"
        return ToolResult(status in {"running", "waiting_approval", "done"},
                          heading + (f"\n{detail}" if detail else ""), meta)

    def create_session() -> None:
        nonlocal child_id
        child_id = store.new_session(task, workspace=config.workspace, initial_model=config.model, delegated_from=parent)

    async def run_child() -> AgentState:
        await _disk(create_session)
        with store.claim(child_id):
            await on_update(report("running", "运行中"))
            initial = await _disk(store.load, child_id)
            state = await _execute(task, config, store, initial, skill_catalog=skill_catalog,
                                   extension_runtime=extensions)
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
                state = await decide_approval(child_id, details["token"], choice, config, store=store,
                                              extension_runtime=extensions)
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

    child = asyncio.create_task(run_child())
    cleanup = None

    def stop_child() -> asyncio.Task[str]:
        nonlocal cleanup

        async def stop() -> str:
            if not child.done():
                child.cancel()
            await asyncio.gather(child, return_exceptions=True)
            try:
                return await _disk(save_stop)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"无法确认子会话的保存状态（{type(exc).__name__}）。"

        # 超时收尾期间按 Ctrl+C 也只请求一次取消，并等待同一次清理。
        if cleanup is None:
            cleanup = asyncio.create_task(stop())
        return cleanup

    try:
        done, _ = await asyncio.wait((child,), timeout=DELEGATION_TIMEOUT)
        if not done:
            detail = await asyncio.shield(stop_child())
            return report("timed_out", f"超时（{DELEGATION_TIMEOUT:g} 秒）", detail)
        try:
            state = child.result()
        except Exception as exc:
            detail = await asyncio.shield(stop_child())
            return report("failed", "失败", f"{type(exc).__name__}。{detail}")
        if state.finished:
            return report("done", "已完成", state.messages[-1].get("content") or "子会话没有返回正文。")
        if state.stop_reason == "requires_approval":
            detail = await asyncio.shield(stop_child())
            return report("failed", "失败", "当前聊天无法显示审批面板，命令未执行。" + detail)
        return report("failed", "失败", state.stop_reason)
    except asyncio.CancelledError:
        stopping = stop_child()
        while not stopping.done():
            try:
                await asyncio.shield(stopping)
            except asyncio.CancelledError:
                continue
        await on_update(report("cancelled", "已取消", stopping.result()))
        raise


async def run_task(
    task: str, config: Config, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, has_steering: Callable[[], bool] | None = None,
    workspace_references: bool = False, images: list[ImageAttachment] | None = None,
    extension_runtime: WorkspaceExtensions | None = None,
    initial_model: str | None = None,
    choose_child_approval: ChildApproval | None = None,
) -> AgentState:
    """创建会话，执行任务并逐步保存。"""
    workspace = Path(config.workspace).resolve()
    if not workspace.is_dir():
        raise ValueError("工作区不存在或不是目录。")
    config = replace(config, workspace=str(workspace))
    if initial_model is not None:
        if initial_model not in config.model_catalog or any(char.isspace() for char in initial_model):
            raise ValueError("模型未配置或名称无效。")
        config = replace(config, model=initial_model)
    catalog = await _disk(discover_skills, config)
    async with _expand_user_input(task, config, catalog, workspace_references=workspace_references,
                                  extension_runtime=extension_runtime,
                                  delegation=choose_child_approval is not None) as (task, workspace_files, prepared_tools):
        store = store or SessionStore(config.session_dir)
        metadata = {"workspace_files": True} if workspace_files else {}
        if initial_model is not None:
            metadata["initial_model"] = initial_model
        image_records = [item.to_record() for item in images] if images else None
        if image_records and not config.image_input_supported:
            raise ImageCapabilityError(
                f"当前模型 {config.model} 未确认支持图片输入；"
                "请设置 AGENT_IMAGE_MODELS、用户模型的 imageInput，或改用支持图片的模型。"
            )
        session_id = await _disk(store.new_session, task, workspace=workspace, images=image_records, **metadata)
        with store.claim(session_id):
            initial = await _disk(store.load, session_id)
            options = {"has_steering": has_steering} if has_steering is not None else {}
            if choose_child_approval is not None:
                options["choose_child_approval"] = choose_child_approval
            if prepared_tools is not None:
                options["prepared_tools"] = prepared_tools
            return await _execute(task, config, store, initial, on_event=on_event, skill_catalog=catalog,
                                  extension_runtime=extension_runtime, **options)


@asynccontextmanager
async def _expand_user_input(raw, config, catalog, history=(), *, workspace_references=False, branch_info=None,
                             extension_runtime: WorkspaceExtensions | None = None, delegation: bool = False):
    """展开输入，并在预检与执行之间保留同一次激活得到的工具表。"""
    template = raw.strip().startswith(PROMPT_PREFIX)
    expanded = await (_disk(expand_prompt_input, raw, config) if template else _disk(expand_skill_input, raw, catalog))
    with_files = (await _disk(attach_workspace_files, raw, expanded, config.workspace)
                  if workspace_references and not template else expanded)
    workspace_files = with_files != expanded
    if not template and with_files == raw:
        yield with_files, workspace_files, None
        return
    prepared = _prepare_turn_tools(config, catalog, extension_runtime, delegation=delegation)
    tools = prepared.registry
    try:
        system, _ = await _disk(build_system_prompt, Path(config.workspace), tools.names(),
                               _shell_path(config), config.input_token_budget, catalog)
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
    finally:
        if extension_runtime is None:
            prepared.extensions.cleanup()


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
        if await _disk(store.navigation_pending, session_id):
            raise ValueError("历史节点等待新的继续要求，请用 chat 打开，不能 resume。")
        if await _disk(store.draft_prompt, session_id) is not None:
            raise ValueError("分支原文尚待编辑提交，请用 chat 打开后提交，不能 resume。")
        initial = await _disk(store.load, session_id)
        if recover_context and initial.stop_reason != "context_overflow":
            raise ValueError(f"仅可恢复 context_overflow 会话；当前状态：{initial.stop_reason or 'ready'}。")
        workspace = await _disk(store.workspace, session_id)
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能自动恢复。")
        if offer_approval and initial.stop_reason == "requires_approval":
            # 交还 CLI 展示绑定请求，禁止直接将暂停快照送入模型循环。
            return initial
        task = next(m["content"] for m in initial.messages if m["role"] == "user")
        options = {"has_steering": has_steering} if has_steering is not None else {}
        if choose_child_approval is not None:
            options["choose_child_approval"] = choose_child_approval
        return await _execute(task, replace(config, workspace=workspace), store, initial,
                              on_event=on_event, recover_context=recover_context,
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
        initial = await _disk(store.load, session_id)
        workspace = await _disk(store.workspace, session_id)
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能追加要求。")
        config = replace(config, workspace=workspace)
        catalog = await _disk(discover_skills, config)
        draft = await _disk(store.draft_prompt, session_id) is not None
        history = initial.messages[:-1] if draft else initial.messages
        if choose_child_approval is not None and await _disk(store.delegated_from, session_id):
            choose_child_approval = None
        async with _expand_user_input(
            prompt, config, catalog, history, workspace_references=workspace_references,
            branch_info=partial(store.branch_info, session_id), extension_runtime=extension_runtime,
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
                navigation = await _disk(store.navigation_pending, session_id)
                initial = initial.steer(prompt) if steering or navigation else initial.next_turn(prompt)
                initial.messages[-1].update(metadata)
            # 在写入新轮之前复查实际请求模型；无能力时不落盘、不消费待处理输入。
            effective = await _disk(session_config, config, store, session_id)
            require_image_support(initial.messages, model=effective.model,
                                  supported=effective.image_input_supported)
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
            options = {"has_steering": has_steering} if has_steering is not None else {}
            if choose_child_approval is not None:
                options["choose_child_approval"] = choose_child_approval
            if prepared_tools is not None:
                options["prepared_tools"] = prepared_tools
            elif extension_runtime is not None:
                options["extension_runtime"] = extension_runtime
            return await _execute(task, replace(config, workspace=workspace), store, initial,
                                  on_event=on_event, skill_catalog=catalog, **options)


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
        if await _disk(store.navigation_pending, session_id):
            raise ValueError("历史节点等待新的继续要求，不能 compact。")
        if await _disk(store.draft_prompt, session_id) is not None:
            raise ValueError("分支原文尚待编辑提交，不能 compact。")
        config = await _disk(session_config, config, store, session_id)
        state = await _disk(store.load, session_id)
        if state.stop_reason in {"requires_approval", "no_progress", "interrupted_tools"}:
            raise ValueError(f"当前停止原因禁止压缩：{state.stop_reason}。")
        workspace = await _disk(store.workspace, session_id)
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定。")
        tools = build_default_registry(
            workspace, bash_path=_shell_path(config),
            bash_fallback_encoding=config.bash_fallback_encoding, bash_options=config.bash_options, discovery_tools=config.discovery_tools,
        )
        if delegation and not await _disk(store.delegated_from, session_id):
            tools.register(replace(DELEGATE_TASK))
        if extension_runtime is None:
            load_workspace_extensions(tools, config, workspace=workspace, reserved_commands=COMMAND_NAMES)
        else:
            extension_runtime.add_tools(tools)
        context = SummaryContext(
            _context_policy(config),
            partial(measured_stream, _configured_stream(config), store=store, session_id=session_id,
                    config=config, purpose="summary"),
        )
        context.restore(state)
        context.branch_summaries = (await _disk(store.branch_info, session_id))["summaries"]
        context.system_prompt, _ = await _disk(
            build_system_prompt, Path(workspace), tools.names(), _shell_path(config), config.input_token_budget,
        )

        async def save_batch():
            context.flush(state)
            await _disk(store.append_step, session_id, state)

        context.on_progress = save_batch
        schemas = tools.schemas()
        try:
            await context.manual(state.messages, schemas, focus=focus)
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
        config = await _disk(session_config, config, store, session_id)
        info = await _disk(store.branch_info, session_id)
        state = await _disk(store.load, session_id)
        if not state.finished and await _disk(store.draft_prompt, session_id) is None and not await _disk(store.navigation_pending, session_id):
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
                result = await summarize(source, policy, stream=partial(
                    measured_stream, _configured_stream(config), store=store, session_id=session_id, config=config,
                    purpose="branch_summary"), on_usage=usage_reported)
                item.update(text=result.text, error=result.error)
                if result.text:
                    workspace = await _disk(store.workspace, session_id)
                    tools = build_default_registry(workspace, bash_path=_shell_path(config),
                        bash_fallback_encoding=config.bash_fallback_encoding, bash_options=config.bash_options, discovery_tools=config.discovery_tools)
                    if delegation and not await _disk(store.delegated_from, session_id):
                        tools.register(replace(DELEGATE_TASK))
                    if extension_runtime is None:
                        load_workspace_extensions(tools, config, workspace=workspace, reserved_commands=COMMAND_NAMES)
                    else:
                        extension_runtime.add_tools(tools)
                    context = SummaryContext(policy, None, enabled=False)
                    context.restore(state)
                    context.branch_summaries = (
                        [*info["summaries"], item] if leaving is None
                        else store.with_switch_summary(info["summaries"], item)
                    )
                    context.system_prompt, _ = await _disk(build_system_prompt, Path(workspace), tools.names(),
                                                          _shell_path(config), config.input_token_budget)
                    # 复用实际发送视图和预算检查，不调用摘要或任务模型。
                    await context(state.messages, tools.schemas())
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
