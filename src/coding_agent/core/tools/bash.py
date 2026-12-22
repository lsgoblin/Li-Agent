"""Bash tool: validated requests, policy checks, bounded merged output.

The workspace is the initial cwd, not a filesystem sandbox. Full raw output
is retained locally only when needed. Process execution lives in local_bash.
"""

from __future__ import annotations

import asyncio
import logging
import os
from inspect import isawaitable
from pathlib import Path
from functools import partial
from dataclasses import replace
from time import monotonic

from agent_core.tools import Tool, ToolResult
from coding_agent.core.disk import run_disk
from coding_agent.core.safety import Decision, SafetyPolicy
from .bash_input import MAX_TIMEOUT, validate_arguments
from .bash_options import BashOptions, resolve_context
from .local_bash import execute_local, resolve_bash
from .output_accumulator import OutputAccumulator, truncate_tail

SCHEMA = {
    "type": "object",
    "properties": {
        "command": {"type": "string", "description": "要执行的 Bash 命令", "minLength": 1},
        "timeout": {"type": "number", "description": "超时秒数，可为小数；省略时无超时",
                    "exclusiveMinimum": 0, "maximum": MAX_TIMEOUT},
    },
    "required": ["command"],
    "additionalProperties": False,
}
_UNSET = object()


async def execute(command=None, timeout=_UNSET, *, workspace_root: str,
                  shell_path: str | None = None, fallback_encoding: str | None = None,
                  approved_command: tuple[str, str] | None = None, on_update=None,
                  options=None, _context=None, _output_keys=(), project_only=False, permissions="default", approval_policy="ask",
                  **unknown) -> ToolResult:
    from ...config import APPROVAL_POLICIES, PERMISSIONS
    if permissions not in PERMISSIONS or approval_policy not in APPROVAL_POLICIES:
        return ToolResult(False, "未知权限或审批策略。", meta={"decision": "deny"})
    if permissions == "read-only":
        return ToolResult(False, "只读模式禁止 Bash。")
    project_only = project_only or permissions == "workspace-write"
    arguments = {"command": command, **unknown}
    if timeout is not _UNSET:
        arguments["timeout"] = timeout
    try:
        validate_arguments(arguments)
    except ValueError as exc:
        return ToolResult(False, str(exc))
    duration = arguments.get("timeout")
    decision = SafetyPolicy(workspace_root).check_command(command)
    if decision is Decision.DENY:
        return ToolResult(False, "命令被安全策略拒绝。", meta={"decision": "deny"})
    try:
        context = _context or await resolve_context(command, workspace_root, options, shell_path, project_only=project_only)
    except (OSError, ValueError) as exc:
        return ToolResult(False, str(exc))
    actual_decision = SafetyPolicy(context["cwd"]).check_command(context["command"])
    if actual_decision is Decision.DENY:
        return ToolResult(False, "实际命令被安全策略拒绝。", meta={"decision": "deny"})
    approved = approved_command in ((context["command"], context["cwd"]),
                                    (command, str(Path(workspace_root).resolve())))
    if approval_policy == "never" and Decision.ASK in (decision, actual_decision):
        if permissions != "full-access" or project_only:
            return ToolResult(False, "当前策略拒绝需要审批的命令。", meta={"decision": "deny"})
        approved = True
    if (decision is Decision.ASK or actual_decision is Decision.ASK) and not approved:
        return ToolResult(False, "该命令需要人工审批，尚未执行。",
                          meta={"decision": "ask", "requires_approval": True, "approval_contract": 3,
                                **({"approval_permissions": permissions} if permissions != "default" else {})})

    limits = options.sandbox_limits if options is not None else {}
    if limits and not project_only:
        return ToolResult(False, "配置资源上限需要使用 Linux 受限命令。", meta={"decision": "deny"})
    root = None
    if project_only:
        root = str(Path(workspace_root).resolve(strict=True))
        root_info = Path(root).stat()
        if (options and options.operations) or not Path(context["cwd"]).resolve().is_relative_to(root):
            return ToolResult(False, "无法保证实际命令在限定工作区内写入。", meta={"decision": "deny"})

    accumulator = None
    started = monotonic()
    dirty = asyncio.Event()
    mutex = asyncio.Lock()
    publisher = job = None

    def result(snapshot, *, status=None):
        output = snapshot["content"]
        content = output or "(无输出)"
        if status is not None:
            content = f"exit_code={status['exit_code']}\n{content}"
            if status.get("cancelled"):
                content += "\n命令已中止，结果未确认，禁止自动重放。"
            if status["timed_out"]:
                content += f"\n命令执行超时（{duration} 秒）"
            content += f"\n耗时：{monotonic() - started:.2f}s"
        if snapshot["truncation"]["truncated"]:
            truncation = snapshot["truncation"]
            end = truncation["total_lines"]
            scope = (f"末行仅保留尾部，共 {end} 行" if truncation["last_line_partial"] else
                     f"显示 {end - truncation['output_lines'] + 1}～{end} / {end} 行")
            content += "\n[输出已截断，" + scope + "；完整日志：" + str(snapshot["full_output_path"]) + "]"
        meta = {**snapshot, "output": output}
        if status is not None:
            meta.update(status)
            meta["error_signature"] = f"{status}\n{output}"
        return ToolResult(status is None or (not status["timed_out"] and status["exit_code"] == 0),
                          content, meta)

    async def publish(snapshot):
        if on_update is not None:
            try:
                value = on_update(result(snapshot))
                if isawaitable(value):
                    await value
            except Exception as exc:
                logging.getLogger(__name__).warning("工具输出观察器失败：%s", type(exc).__name__)

    async def snapshot():
        async with mutex:
            return await run_disk(accumulator.snapshot)

    from ..export import OutputFilter
    output_filter = OutputFilter(_output_keys)
    received = 0

    async def on_data(data):
        nonlocal received
        async with mutex:
            received += len(data)
            if received > (options or BashOptions()).max_output_bytes:
                raise ValueError("Bash 原始输出超出字节限制，已停止。")
            clean = output_filter.feed(data)
            if clean:
                await run_disk(accumulator.append, clean)
                dirty.set()

    async def updates():
        while True:
            await dirty.wait()
            await asyncio.sleep(.1)
            async with mutex:
                dirty.clear()
                current = await run_disk(accumulator.snapshot)
            await publish(current)

    async def stop_updates():
        if publisher is not None:
            publisher.cancel()
            await asyncio.gather(publisher, return_exceptions=True)

    try:
        accumulator = OutputAccumulator(encoding=fallback_encoding or "utf-8", log_dir=root)
        await publish(await snapshot())
        if root and (Path(root).resolve(strict=True) != Path(root) or not os.path.samestat(Path(root).stat(), root_info)):
            raise ValueError("启动前工作区已变化。")
        if on_update is not None:
            publisher = asyncio.create_task(updates())
        backend = options.operations if options is not None and options.operations else execute_local
        job = asyncio.create_task(backend(context["command"], context["cwd"], on_data=on_data,
                                         timeout=duration, env=context["env"], shell_path=context["shell_path"],
                                         **({"sandbox_limits": limits} if limits else {}),
                                         **({"write_root": root} if root else {})))
        try:
            if publisher is not None:
                done, _ = await asyncio.wait({job, publisher}, return_when=asyncio.FIRST_COMPLETED)
                if publisher in done:
                    publisher.result()
            status = await job
        except BaseException as error:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            await stop_updates()
            try:
                try:
                    if not accumulator.failed:
                        await run_disk(accumulator.finish)
                        current = await snapshot()
                        if isinstance(error, asyncio.CancelledError):
                            value = result(current, status={"exit_code": None, "timed_out": False, "cancelled": True})
                            if on_update is not None:
                                try:
                                    response = on_update(value)
                                    if isawaitable(response):
                                        await response
                                except Exception:
                                    pass
                finally:
                    await run_disk(accumulator.close)
            except Exception as cleanup:
                if isinstance(error, asyncio.CancelledError):
                    error.add_note(f"输出收尾失败：{type(cleanup).__name__}，请核对本地日志。")
                    logging.getLogger(__name__).error("取消时输出收尾失败：%s", type(cleanup).__name__)
                    raise error from cleanup
                raise
            raise
        await stop_updates()
        try:
            tail = output_filter.feed(b"", final=True)
            if tail:
                await run_disk(accumulator.append, tail)
            await run_disk(accumulator.finish)
        finally:
            await run_disk(accumulator.close)
        current = await snapshot()
        await publish(current)
        return result(current, status=status)
    except asyncio.CancelledError:
        raise
    except (OSError, LookupError, ValueError, RuntimeError, TimeoutError) as exc:
        partial = truncate_tail(accumulator.tail)["content"] if accumulator is not None else ""
        from ..export import mask_known
        error = mask_known(str(exc), _output_keys)
        signature = mask_known(str(getattr(exc, 'strerror', None)), _output_keys)
        return ToolResult(False, f"命令执行失败：{error}\n{partial}",
                          meta={"error_signature": f"{type(exc).__name__}:{signature}\n{partial}"})


BASH = Tool(
    name="bash",
    description="使用 Shell 执行命令，初始目录为工作区；返回合流输出尾部最多 2000 行或 51200 字节，先达到者生效；截断时可查看完整日志。",
    parameters=SCHEMA, execute=execute, supports_updates=True,
)


def create_bash_tool(workspace_root=".", *, options=None, shell_path=None, fallback_encoding=None):
    return replace(BASH, execute=partial(execute, workspace_root=workspace_root, options=options,
                                        shell_path=shell_path, fallback_encoding=fallback_encoding))
