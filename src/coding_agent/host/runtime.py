"""组装模型、编程工具和自动摘要策略。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from agent_ai.catalog import probe_efforts
from agent_core.events import EventHook
from agent_core.loop import run
from agent_core.state import PROTECTED_STOPS, AgentState
from agent_core.tools import ToolResult
from coding_agent.core.context import SummaryContext as SummaryContext
from coding_agent.core.context import summarize
from coding_agent.core.prompt_templates import PROMPT_PREFIX, expand_prompt_input
from coding_agent.core.skills import expand_skill_input
from coding_agent.host import children, delegation, groups
from coding_agent.host.binding import bind_session
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.capabilities import AgentCapabilities
from coding_agent.host.children import ChildApproval
from coding_agent.host.children import new_delegation_parent as new_delegation_parent
from coding_agent.host.config import ApprovalConfig, Config, valid_provider_url
from coding_agent.host.disk import run_disk as _disk
from coding_agent.host.events import PluginEvents
from coding_agent.host.extensions import (
    WorkspaceExtensions,
)
from coding_agent.host.file_references import FileReferenceError, attach_workspace_files
from coding_agent.host.groups import list_groups as list_groups
from coding_agent.host.groups import stop_group as stop_group
from coding_agent.host.images import (
    ImageAttachment,
    ImageCapabilityError,
    model_view,
    require_image_support,
    to_wire_messages,
)
from coding_agent.host.lifecycle import AgentRuntime
from coding_agent.host.metrics import measured_stream
from coding_agent.host.presets import session_binding
from coding_agent.host.runner import run_turn
from coding_agent.host.security import Security
from coding_agent.host.services import context_provider, model_adapter, open_store
from coding_agent.host.session.export import redact
from coding_agent.host.session.store import SessionStore
from coding_agent.host.workspace import bind_workspace
from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.plugin_runtime.providers import ModelTarget

from . import requests
from .approvals import approval_details as approval_details
from .approvals import resolve_approval
from .requests import model_turn


def session_config(config: Config, store: SessionStore, session_id: str) -> Config:
    return bind_session(config, store.snapshot(session_id).header)


async def switch_model(session_id: str, model: str, config: Config, *, store: SessionStore | None = None, confirm_history=False) -> None:
    if model not in config.model_catalog:
        raise ValueError("模型未配置，请用 /model 查看可选名称。")
    store = open_store(config, store)
    with store.claim(session_id):
        target = replace(config, model=model)
        adapter = model_adapter(target)
        _, previous = await _disk(store.selection, session_id)
        if previous or config.providers:
            state = await _disk(store.load, session_id)
            _check_session_images(state, target)
            view = model_view(state.messages, supported=target.image_input_supported)
            try:
                adapter.validate_history(to_wire_messages(view), ModelTarget.from_config(target))
            except (ValueError, TypeError, AttributeError, KeyError):
                raise ValueError("历史工具调用不兼容，无法切换。") from None
            if previous != target.endpoint_id and confirm_history is not True:
                destination = urlsplit(target.base_url).hostname
                raise ValueError(f"后续请求会将历史、工具结果及兼容图片发送给 {model}（{destination}）。"
                                 f"确认请执行 /model {model} --confirm-history")
        await _disk(store.select_model, session_id, model, target.endpoint_id)


DELEGATION_TIMEOUT = 180


def _check_session_images(state, config):
    supported = config.image_input_supported
    require_image_support(model_view(state.messages, supported=supported), model=config.model, supported=supported)


def _summary_stream(config, store, plugins, purpose="summary", *, services=None):
    raw = requests.configured_stream(config, services)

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


def _summary_context(config, store, plugins, services, *, enabled=True):
    provider = context_provider(config, services=services)
    context = provider.create(provider.policy(config), _summary_stream(config, store, plugins, services=services),
                              enabled=enabled)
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
        config = await _disk(bind_session, config, header)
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
                _child_runner(), config=config, store=store, parent=initial.session_id,
                skill_catalog=capabilities.catalog, policy=delegation.capture(config, capabilities.registry.names()),
                choose_approval=choose_child_approval,
            )
        tools = capabilities.execution_tools(
            Security(store, initial.session_id, config), dispatch_child=dispatch,
            on_child_result=partial(children.save_child_result, store, initial.session_id),
        )
        return await run_turn(
            task, store, initial, capabilities, tools=tools, run_loop=capabilities.services["loop"](run),
            raw_stream=requests.configured_stream(config, capabilities.services), plugins=plugins,
            context=_summary_context(config, store, plugins, capabilities.services, enabled=config.use_summary),
            on_event=on_event, has_steering=has_steering, recover_context=recover_context,
            branch_summaries=header["branch_summaries"],
        )


async def decide_approval(
    session_id: str, token: str, choice: str, config: Config | ApprovalConfig, *, store: SessionStore | None = None,
    on_event: EventHook | None = None, extension_runtime: WorkspaceExtensions | None = None,
    choose_child_approval: ChildApproval | None = None, has_steering: Callable[[], bool] | None = None,
) -> AgentState:
    return await resolve_approval(
        session_id, token, choice, config, store=store, on_event=on_event, extension_runtime=extension_runtime,
        choose_child_approval=choose_child_approval, has_steering=has_steering, continue_turn=_execute,
    )


async def run_delegation(*args, **kwargs):
    return await interface("builtin.subagent").run_delegation(*args, **kwargs)


def _child_runner():
    """每次操作绑定当前宿主的模型循环、审批入口和超时，不让委派模块导入应用。"""
    return partial(
        children.delegate_task, session_config=bind_session, check_images=_check_session_images,
        execute_child=_execute, approval_details=approval_details, decide_approval=decide_approval,
        run_delegation=run_delegation, timeout=DELEGATION_TIMEOUT,
    )


async def send_child(parent: str, child: str | None, task: str, config: Config, *, store: SessionStore,
                     choose_child_approval: ChildApproval, on_update, extension_runtime=None,
                     role=None, model=None) -> ToolResult:
    return await children.send_child(
        parent, child, task, config, store=store, session_config=bind_session, dispatch_child=_child_runner(),
        choose_child_approval=choose_child_approval, on_update=on_update, extension_runtime=extension_runtime,
        role=role, model=model,
    )


async def deliver_child(parent: str, child: str, config: Config, *, store: SessionStore,
                        extension_runtime: WorkspaceExtensions | None = None) -> bool:
    return await children.deliver_child(parent, child, config, store=store, session_config=bind_session,
                                        extension_runtime=extension_runtime)


async def send_group(parent: str, items: list[dict], config: Config, *, store: SessionStore,
                     on_update=None, extension_runtime=None):
    return await groups.send_group(
        parent, items, config, store=store, session_config=bind_session, dispatch_child=_child_runner(),
        on_update=on_update, extension_runtime=extension_runtime,
    )


async def deliver_group(parent, group_id, config, *, store, extension_runtime=None):
    return await groups.deliver_group(parent, group_id, config, store=store, session_config=bind_session,
                                     extension_runtime=extension_runtime)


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
        store = open_store(config, store)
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
        provider = context_provider(config, services=prepared.services)
        view = provider.view(fixed, system_prompt=system, branch_summaries=branches)
        policy = provider.policy(config)
        if await policy.calculate(provider.compact, view, policy, tools=tools.schemas()):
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
    store = open_store(config, store)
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
    store = open_store(config, store)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        initial = snapshot.load()
        workspace = header.get("workspace")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定，不能追加要求。")
        config = await _disk(bind_workspace, config, workspace)
        config = await _disk(bind_session, config, header)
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


async def refresh_efforts(config, store, session_id, extensions):
    """Validate the selected model without sending the session to the provider."""
    with store.claim(session_id) if session_id else nullcontext():
        if session_id:
            snapshot = await _disk(store.snapshot, session_id)
            header, state = snapshot.header, snapshot.load()
            if state.stop_reason in PROTECTED_STOPS:
                raise ValueError(f"当前停止原因禁止探测：{state.stop_reason}。")
            bound = await _disk(bind_session, config, header)
            if bound.model != config.model or bound.endpoint_id != config.endpoint_id:
                raise ValueError("当前模型已变化，请重新查看 /model。")
            config = bound
        else:
            state, header = AgentState(), {}
        probe = model_adapter(config).efforts
        if probe is None or not valid_provider_url(config.base_url):
            raise ValueError("当前协议或地址不支持刷新推理档位。")
        security = Security(store, session_id, config)
        if security.enabled and not session_id:
            raise ValueError("启用了会话预算或审计，请先打开会话再刷新档位。")
        async with model_turn(config, state, header, extensions, False) as (_, plugins):
            if not await plugins.allow("before_model_request", purpose="effort"):
                raise PermissionError("宿主或插件拒绝刷新推理档位。")
            async with security.guard("model", "effort") as request:
                phase = "unknown"
                try:
                    async with asyncio.timeout(10):
                        levels = await probe(probe_efforts, ModelTarget.from_config(config))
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
    store = open_store(config, store)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        if header.get("navigation_pending"):
            raise ValueError("历史节点等待新的继续要求，不能 compact。")
        if header.get("draft_prompt") is not None:
            raise ValueError("分支原文尚待编辑提交，不能 compact。")
        config = await _disk(bind_session, config, header)
        state = snapshot.load()
        if state.stop_reason in PROTECTED_STOPS:
            raise ValueError(f"当前停止原因禁止压缩：{state.stop_reason}。")
        workspace = header.get("workspace")
        if workspace is None or not Path(workspace).is_dir():
            raise ValueError("会话缺少有效工作区绑定。")
        config = await _disk(bind_workspace, config, workspace)
        async with model_turn(config, state, header, extension_runtime, delegation) as (caps, plugins):
            context = _summary_context(config, store, plugins, caps.services)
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
    store = open_store(config, store)
    with store.claim(session_id):
        snapshot = await _disk(store.snapshot, session_id)
        header = snapshot.header
        config = await _disk(bind_session, config, header)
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
            if not source:
                item.update(error="no_new_history", usage_known=True)
            else:
                async with model_turn(config, state, header, extension_runtime, delegation) as (caps, plugins):
                    provider = context_provider(config, services=caps.services)
                    policy = provider.policy(config)
                    result = await provider.summarize_branch(summarize)(
                        source, policy, stream=_summary_stream(config, store, plugins, "branch_summary",
                                                              services=caps.services), on_usage=usage_reported)
                    item.update(text=result.text, error=result.error)
                    if result.text:
                        context = provider.create(policy, None, enabled=False)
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
