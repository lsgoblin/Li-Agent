"""审批核对、持锁决策与执行。保存结果后才允许继续对话。"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AsyncExitStack
from copy import deepcopy
from inspect import isawaitable
from time import monotonic
from uuid import uuid4

from agent_core.events import EventHook, RunEvent
from agent_core.state import AgentState
from agent_core.tools import ToolResult
from coding_agent.host.binding import bind_session
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.children import ChildApproval
from coding_agent.host.config import ApprovalConfig, Config
from coding_agent.host.disk import run_disk as _disk
from coding_agent.host.extensions import (
    WorkspaceExtensions,
    can_borrow_extensions,
    sources_current,
)
from coding_agent.host.permissions import check_tool, permits, source_current
from coding_agent.host.safety import project_only
from coding_agent.host.security import Security
from coding_agent.host.services import open_store
from coding_agent.host.session.approval import StaleApprovalError
from coding_agent.host.session.store import SessionStore
from coding_agent.host.shell.bash_options import context_binding, resolve_context
from coding_agent.host.shell.execution import execute as execute_bash
from coding_agent.host.shell.local_bash import resolve_bash
from coding_agent.host.workspace import bind_workspace
from coding_agent.host.workspace import shell_path as _shell_path
from coding_agent.plugin_runtime.hooks import filter_result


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
    store = open_store(config, store)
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


async def resolve_approval(
    session_id: str, token: str, choice: str, config: Config | ApprovalConfig, *, continue_turn, store: SessionStore | None = None,
    on_event: EventHook | None = None, extension_runtime: WorkspaceExtensions | None = None,
    choose_child_approval: ChildApproval | None = None, has_steering: Callable[[], bool] | None = None,
) -> AgentState:
    """只由显式用户入口调用；不放宽普通 resume，也不恢复未决工具。"""
    if choice != "cancel" and isinstance(config, ApprovalConfig):
        raise ValueError("继续执行需要完整运行配置。")
    store = open_store(config, store)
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
            bound = await _disk(lambda: bind_session(bound, store.snapshot(session_id).header))
            runtime = await AgentBuilder.build(bound, extension_runtime)
            caps = await scope.enter_async_context(runtime.turn(
                [], delegated=bool(bound._delegated_from), discover_mcp=False))
            if (not mcp and name not in caps.registry.names()) or not await check_tool(
                    bound, caps.extensions, name, deepcopy(checked["arguments"])):
                raise ValueError("当前工具权限禁止执行审批请求")
            if mcp:
                from coding_agent.plugin_runtime.interfaces import interface
                prepare_approved = interface("builtin.mcp").prepare_approved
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
                elif not permits(bound, name) or not await _disk(source_current, name):
                    result = ToolResult(False, "审批期间工具来源或权限已变化，未执行请求。")
                elif mcp:
                    result = await dispatch()
                    result = await filter_result(extension_runtime, name, result)
                else:
                    from coding_agent.host.session.export import known_keys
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
        config = await _disk(bind_workspace, config, request["workspace"])
        return await continue_turn(task, config, store, initial, on_event=on_event,
                                   extension_runtime=extension_runtime, has_steering=has_steering,
                                   choose_child_approval=choose_child_approval)
