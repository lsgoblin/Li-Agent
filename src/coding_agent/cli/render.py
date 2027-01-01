"""Rich 终端展示，供 CLI 消费运行结果与后续流式事件。"""

import asyncio
from dataclasses import replace
import json
from time import monotonic
import os
import shlex
from collections import defaultdict
from pathlib import Path

from rich.console import Console
from rich.text import Text
from rich.tree import Tree
from .delta_guard import DeltaGuard
from rich.live import Live
from .transcript import TERMINAL_MARKDOWN_THEME, Transcript, safe_text, SafeMarkdown, field_text

from agent_core.state import AgentState
from agent_core.events import RunEvent
from coding_agent.host.config import PRICE_BUCKETS, ApprovalConfig, Config, ModelPricing
from coding_agent.host.session.export import known_keys, mcp_arguments, redact
from coding_agent.host.images import IMAGE_TOKEN_ESTIMATE
from coding_agent.host.metrics import estimate_model_cost
from .status import metrics_text

console = Console(theme=TERMINAL_MARKDOWN_THEME)
status_console = Console(stderr=True)


def terminal_text(text: str) -> str:
    """将终端控制码变为可见文本，保留换行和制表符。"""
    return safe_text(text)


def tool_preview(text: str, width: int, *, lines: int = 12, hint: str = "--verbose-tools 查看完整返回") -> str:
    wrapped = Text(terminal_text(text)).wrap(status_console, max(1, width), overflow="fold")
    if len(wrapped) <= lines:
        return "\n".join(line.plain for line in wrapped)
    head = lines * 2 // 3
    suffix = f"；{hint}" if hint else ""
    return ("\n".join(line.plain for line in wrapped[:head])
            + f"\n…（省略 {len(wrapped) - lines} 个显示行{suffix}）\n"
            + "\n".join(line.plain for line in wrapped[-(lines - head):]))


def bash_output(meta, width, *, expanded=False):
    output = terminal_text(meta.get("output", "")) or "(无输出)"
    wrapped = Text(output).wrap(status_console, max(1, width), overflow="fold")
    if not expanded and len(wrapped) > 5:
        output = f"…（此前省略 {len(wrapped) - 5} 个显示行）\n" + "\n".join(line.plain for line in wrapped[-5:])
    warnings = []
    truncation = meta.get("truncation", {})
    if truncation.get("truncated"):
        if truncation["last_line_partial"]:
            warnings.append("输出截断：末行仅显示尾部")
        else:
            end = truncation["total_lines"]
            warnings.append(f"输出截断：显示 {end - truncation['output_lines'] + 1}～{end} / {end} 行")
    if meta.get("full_output_path"):
        warnings.append("完整日志：" + field_text(meta["full_output_path"]))
    if meta.get("timed_out"):
        warnings.append("命令执行超时")
    if meta.get("cancelled"):
        warnings.append("命令已中止，结果未确认")
    if meta.get("exit_code") is not None:
        warnings.append(f"exit_code={meta['exit_code']}")
    return output, "\n".join(warnings)


def _step_limit_text(max_steps: int | None) -> str:
    return "unlimited" if max_steps is None else str(max_steps)


def approval_text(request: dict, config: Config | ApprovalConfig, *, interactive: bool = False) -> str:
    """展示脱敏的待审批请求。独立 CLI 同时展示完整执行绑定和标识。"""
    secrets = (config.api_key, *Config.export_secrets_from_env())
    if request.get("approval_contract") == 4:
        if isinstance(config, Config):
            secrets += tuple(provider.key for provider in config.providers.values())
        call = request["call"]
        name = call["function"]["name"]
        _, service, key = name.split("__", 2)
        lines = ["MCP 调用（仅此一次）", "工作区  " + field_text(redact(request["workspace"], secrets)),
                 f"服务  {service} · 工具  {key}",
                 "参数  " + field_text(mcp_arguments(call["function"]["arguments"], secrets)),
                 "服务可产生外部副作用，请核实参数后决定。"]
        if not interactive:
            lines.append(f"approval_token={request['token']} call_id={field_text(redact(call['id'], secrets))}")
        return "\n".join(lines)

    def fields(value):
        if isinstance(value, dict):
            return {field_text(k): fields(v) for k, v in value.items()}
        if isinstance(value, list):
            return [fields(v) for v in value]
        return field_text(value) if isinstance(value, str) else value

    safe = fields(redact(request, secrets))
    args = safe.get("arguments") or {}
    exec_args = safe.get("execution_arguments") or {}
    binding = safe.get("execution_binding") or {}
    command = str(args.get("command", ""))
    if interactive:
        actual = binding.get("command", command)
        cwd = binding.get("cwd", safe.get("workspace", ""))
        lines = [f"工作目录  {cwd}", f"命令  {actual}"]
        if command != actual:
            lines.append(f"原始命令  {command}")
        if exec_args.get("timeout") is not None:
            lines.append(f"超时  {exec_args['timeout']} 秒")
        if env := safe.get("env_overrides"):
            lines.append("环境差异  " + "  ".join(f"{k}={v}" for k, v in env.items()))
        return "\n".join(lines)
    lines = ["待审批请求（仅此命令；不授权同批其他工具或后续命令）"]
    if safe.get("legacy_review_required"):
        lines.append("历史 token 仅供核对；请重新核对此处实际执行上下文，使用当前 approval_token。")
    lines.append("命令: " + command)
    if exec_args.get("command") != command:
        lines.append("实际执行命令: " + str(exec_args.get("command", "")))
    if "timeout" in args:
        lines.append("timeout: " + str(args["timeout"]))
    if "timeout" in exec_args and exec_args.get("timeout") != args.get("timeout"):
        lines.append("实际 timeout: " + str(exec_args["timeout"]))
    scope = f"工作区: {safe.get('workspace', '')}  Shell: {safe.get('shell', '')}"
    lines.append(scope)
    if binding:
        lines.append("执行绑定:")
        for key in ("command", "cwd", "shell", "env_sha256", "operations"):
            if key in binding:
                value = binding[key]
                if key == "command" and value == command:
                    value = "同上"
                lines.append(f"  {key}: {value}")
    env = safe.get("env_overrides") or {}
    if env:
        lines.append("env 差异: " + "  ".join(f"{k}={v}" for k, v in env.items()))
    if "legacy_token" in safe:
        lines.append("legacy_token=" + str(safe["legacy_token"]))
    lines.append(f"approval_token={safe['token']} call_id={safe['call']['id']}")
    return "\n".join(lines)


def render_approval(request: dict, config: Config | ApprovalConfig) -> None:
    console.print(terminal_text(approval_text(request, config)), markup=False, highlight=False, emoji=False)


def render_usage(items: list[dict], prices: dict[str, ModelPricing]) -> None:
    """展示逐请求指标和按币种分组的估算小计。"""
    by_model = defaultdict(list)
    for item in items:
        by_model[item["model"]].append(item)
    secrets = Config.export_secrets_from_env()
    lines = ["按当前用户单价估算，实际费用以账单为准。", metrics_text(items)]
    subtotals = {}
    covered = 0
    for model, requests in sorted(by_model.items()):
        pricing = prices.get(model)
        amount, estimated, missing = estimate_model_cost(requests, pricing)
        covered += estimated
        lines.append(f"模型 {terminal_text(redact(model, secrets))} · {metrics_text(requests)}")
        if pricing:
            rates = " ".join(f"{key}={pricing.rates.get(key, '?')}" for key in PRICE_BUCKETS)
            lines.append(f"  当前单价 {pricing.currency} / {pricing.per_tokens} token · {rates}")
        if amount is not None and pricing:
            subtotals[pricing.currency] = subtotals.get(pricing.currency, 0) + amount
            lines.append(f"  估算小计 {amount:.12g} {pricing.currency} · 覆盖 {estimated}/{len(requests)} 请求")
        if missing:
            lines.append("  未估算 · " + "，".join(f"{reason} {count} 请求" for reason, count in missing.items()))
    lines.append(f"估算覆盖 {covered}/{len(items)} 个已记录请求")
    if subtotals:
        amounts = " / ".join(f"{amount:.12g} {currency}" for currency, amount in sorted(subtotals.items()))
        lines.append(f"按币种估算小计（仅覆盖请求） {amounts}")
    else:
        lines.append("费用估算未知")
    for line in lines:
        console.print(line, markup=False, highlight=False, emoji=False)


def _resume_command(session_id: str, sessions_dir: Path | None, options: str = "") -> str:
    command = f"li-agent resume {session_id}{options}"
    if sessions_dir is not None:
        directory = sessions_dir.as_posix()
        if os.name == "nt":
            # 与 PowerShell EscapeSingleQuotedStringContent 的字符集合一致。
            for quote in "'\u2018\u2019\u201a\u201b":
                directory = directory.replace(quote, quote * 2)
            quoted = f"'{directory}'"
        else:
            quoted = shlex.quote(directory)
        command += f" --sessions-dir {quoted}"
    return command


def model_length_notice(
    request: dict | None, session_id: str, *, sessions_dir: Path | None = None,
    temporary: bool = False, in_chat: bool = False, can_resume: bool = True,
) -> str:
    if request is None:
        text = "模型响应被截断。当次输出上限未记录。"
    elif (output_limit := request["max_output_tokens"]) is None:
        text = "模型响应被截断。本次输出上限由服务端决定。"
    else:
        sources = request.get("budget_sources", {})
        source = sources.get("max_output_tokens", "历史记录未保存来源")
        text = f"模型响应被截断。本次输出上限 {output_limit:,} token（{source}）。"
    if not can_resume:
        return text
    if temporary:
        return text + ("\n输入 /resume 从当前会话进度重新请求。" if in_chat else "\n临时会话随进程结束。")
    command = _resume_command(session_id, sessions_dir)
    return text + "\n从已保存的进度重新请求被截断的步骤\n" + command


def render_model_length(state: AgentState, config: Config, *, temporary: bool = False) -> None:
    if state.stop_reason == "model_length":
        request = {"max_output_tokens": config.max_output_tokens, "budget_sources": config.budget_sources}
        notice = model_length_notice(request, state.session_id, sessions_dir=Path(config.session_dir).resolve(),
                                     temporary=temporary)
        status_console.print(terminal_text(redact(notice, (config.api_key, *Config.export_secrets_from_env()))),
                             markup=False, highlight=False, emoji=False, soft_wrap=True)


def _diagnostic_history(info):
    evidence = info.get("tool_evidence")
    if evidence:
        yield (f"工具提议={evidence['proposed']} 需审批={evidence['approval_required']} "
               f"审批后结果={evidence['approved_results']}")
        for label, key in (("最近 Bash 退出", "last_bash"), ("最近识别的检查", "last_check")):
            item = evidence[key]
            if item:
                yield (f"{label} {item.get('kind', 'bash')} node={item['node']} "
                       f"exit_code={item['exit_code']} approved={item['approved']}")
            else:
                yield f"{label} unknown"
        check = evidence["last_check"]
        change = evidence["last_change"]
        if change and (not check or change > check["node"]):
            yield f"待核验：写入或编辑 node={change} 后未识别到检查。"
        if check and check["exit_code"] != 0:
            yield "待核验：最近识别的检查返回非零退出码。"
        yield "退出码仅对应该命令，其他验收项完成情况未知。"

    timeline = info.get("timeline", [])
    recent = set(range(max(0, len(timeline) - 5), len(timeline)))
    # 同一覆盖范围的后续回退不能遮住首次摘要失败。
    need_trim = True
    for i in reversed(range(len(timeline))):
        trace = timeline[i].get("context_trace")
        if not trace or trace["trigger"] != "input_budget":
            continue
        if need_trim:
            recent.add(i)
            need_trim = False
        if trace["summary"] not in ("disabled", "already_attempted", "no_room"):
            recent.add(i)
            if i and timeline[i - 1]["purpose"] == "summary" and trace["summary"] in (
                "applied", "stream_error", "response_error", "candidate_overflow"
            ):
                recent.add(i - 1)
            break
    if recent:
        yield f"请求记录（选取 {len(recent)}/{len(timeline)}，按时间排列，不重复计入快照）"
    for i in sorted(recent):
        row = timeline[i]
        usage = row.get("usage") or {}
        values = [usage.get(k) for k in ("prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens")]
        tokens = "/".join("unknown" if v is None else str(v) for v in values)
        position = f"step={row['step']}" if "step" in row else f"after_step={row['after_step']}"
        yield (f"#{i+1} {row['purpose']} {position} outcome={row.get('outcome', 'unknown')} "
               f"in/out/cache_read/cache_write={tokens}")
        if row["purpose"] != "main":
            continue
        trace = row.get("context_trace")
        if not trace:
            yield "  裁剪与估算来源 unknown"
            continue
        yield (f"  消息 {trace['before']}→{trace['after']} 发送={row['message_count']} "
               f"触发={trace['trigger']} 恢复缩减={trace['recovered']}")
        yield (f"  估算 {trace['source']}={trace['estimate']} → {trace['sent_source']}={row['input_estimate']} "
               f"保留组={trace['kept']} 移除组={trace['removed']}")
        yield (f"  自动摘要={trace['summary']} 输入估算={trace['summary_input'] if trace['summary_input'] is not None else 'unknown'} "
               f"目标={trace['target'] if trace['target'] is not None else 'unknown'} "
               f"覆盖={trace['covered_before']}→{trace['covered_after']}")


def render_diagnostics(
    info: dict, *, config: Config | None = None, sessions_dir: Path | None = None,
) -> None:
    secrets = (*Config.export_secrets_from_env(), *((config.api_key,) if config else ()))
    info = redact(info, secrets)
    status = info["status"]
    messages = {
        "done": "本轮正常结束；可用 chat 打开后追问。模型结束不等于代码验证通过。",
        "ready": "任务已保存，尚未正常完成。",
        "cancelled": "任务已中止；先核对有无未决工具。",
        "requires_approval": "工具请求需要审批，尚未执行。可用 chat 打开会话，或用 approval ID 查看详情。",
        "no_progress": "重复动作导致停止；核对原因后另开任务，不自动重试。",
        "interrupted_tools": "工具可能已执行，结果未确认；先核对工作区，禁止自动重放。",
        "fork_draft": "分支等待编辑原文；用 chat 打开后显式提交，不能 resume。",
        "navigation": "历史节点等待新的继续要求；用 chat 打开，不能 resume。",
        "steered": "任务暂停在安全方向调整边界，尚未完成。",
        "max_steps": "本轮达到步数上限。核对进展后可直接 resume 以不限步数继续，也可用 --max-steps 设置新的总上限。",
        "context_overflow": info.get("context_error") or "发送视图超出输入预算。",
        "model_length": "模型返回 length。",
        "model_empty_answer": EMPTY_ANSWER_NOTICE,
        "invalid_response": "模型响应格式或结束标记无效。",
        "model_error:AuthenticationError": "当次请求的认证被接口拒绝。先用 credentials 检查来源，再核对凭据与端点。",
    }
    reason = messages.get(status, "模型接口调用失败；核对凭据、模型名称、端点和网络。" if status.startswith("model_error:") else "查看保存状态后再决定后续操作。")
    request = info["request"]
    lines = [f"session_id={info['session_id']} name={json.dumps(info['name'], ensure_ascii=False)}",
             f"workspace={info['workspace']} exists={info['workspace_exists']} version={info['version']}",
             f"stop_reason={status} steps={info['step']} turn_steps={info['turn_steps']}",
             f"原因与建议：{reason}",
             f"tokens in={info['tokens_in']} out={info['tokens_out']}（完整快照中的已报告累计量；不保证完整计费量）",
             f"messages={info['messages']} tool_calls={info['tool_calls']}",
             *([f"images={info['image_count']}（本地按每张 {IMAGE_TOKEN_ESTIMATE} token 估算输入；文件大小上限与 token 预算分别处理）"]
               if info.get("image_count") else []),
             f"工具失败文本标记={len(info['tool_failure_markers'])}，最近位置=" + json.dumps(info['tool_failure_markers'][-5:], ensure_ascii=False),
             f"compact_summary={info['has_summary']} summary_until={info['summary_until']} "
             f"summary_error={info['summary_error'] or 'none'} branch_summaries={info['branch_summary_count']} "
             f"branch_summary_error={info['branch_summary_error'] or 'none'}"]
    if request:
        output_limit = request["max_output_tokens"]
        output_label = str(output_limit) if output_limit is not None else "未指定（由服务端决定）"
        reserve = request.get("output_token_reserve")
        reserve_label = f" output_token_reserve={reserve}" if reserve is not None else ""
        lines.append(f"最后主模型请求尝试：step={request['step']} model={request['model']} "
                     f"input_estimate={request['input_estimate']} input_budget={request['input_budget']} "
                     f"max_output_tokens={output_label}{reserve_label} max_steps={_step_limit_text(request['max_steps'])} "
                     f"messages_sent={request['message_count']}")
        if sources := request.get("budget_sources"):
            lines.append("预算来源  " + "  ".join(f"{field}={source}" for field, source in sources.items()))
        lines.append("input_estimate 是当时发送视图（含工具与摘要）的预算估算；新消息或压缩后会重新估算。")
    else:
        lines.append("最后主模型请求：unknown（旧日志未记录，或请求尚未形成完整快照）")
    lines.extend(_diagnostic_history(info))
    if metrics := info.get("request_metrics"):
        latest = metrics[-1]
        if trace := latest.get("stream"):
            errors = " → ".join(trace["errors"]) or "无"
            lines.append(f"最近流 {latest['purpose']} 分片={trace['chunks']} 阶段={trace['phase']} "
                         f"首片秒={trace['first']} 末片秒={trace['last']} 异常链={errors}")
    if info["uncheckpointed_request"]:
        attempt = info["uncheckpointed_request"]
        if attempt["max_steps"] is None:
            attempt = {**attempt, "max_steps": _step_limit_text(None)}
        lines.append("尚未形成完整快照的请求尝试：" + json.dumps(attempt, ensure_ascii=False))
    if info["pending"]:
        lines.append("未决批次（与完整快照分开，不重复相加）：" + json.dumps(info["pending"], ensure_ascii=False))
    if info.get("summary_pending_until"):
        lines.append(f"摘要阶段={info['summary_stage']} 已覆盖至={info['summary_until']} "
                     f"尝试至={info['summary_attempted_until']} 待处理至={info['summary_pending_until']}")
    if info.get("summary_missing_usage"):
        lines.append(f"摘要请求用量缺失={info['summary_missing_usage']} 次，累计仅含已报告用量。")
    if not info["workspace_exists"]:
        lines.append("工作区不存在或未绑定，不能自动恢复。")
    if status == "context_overflow" and info["workspace_exists"] and info["version"] == 2:
        if info.get("image_count"):
            lines.append(f"当前会话含 {info['image_count']} 张图片；本地按每张 {IMAGE_TOKEN_ESTIMATE} token 估算输入。"
                         "可减少图片张数或改用更小的图片，或提高 AGENT_CONTEXT_TOKEN_BUDGET。")
        lines.append("可精简用户和项目规则，检查 AGENT_SKILL_PATHS，用 resume --no-skills 关闭自动技能发现。")
        lines.append("核对模型限制后可调整 AGENT_CONTEXT_TOKEN_BUDGET，再运行普通 resume。")
        if not info["can_recover_context"]:
            lines.append("当前没有可缩减的工具结果正文。")
    if info["can_recover_context"]:
        lines.append("最新一组是已保存的工具结果，可尝试缩减发送视图中的结果正文。完整结果可用 export 导出。")
    if info["can_try_resume"] and status != "model_length":
        lines.append("可尝试 resume，仍需通过运行时的工作区、锁和预算校验。")
    if config:
        lines.append(redact(f"当前进程配置：model={config.model} input_budget={config.input_token_budget} "
                            f"max_steps={_step_limit_text(config.max_steps)}（与历史请求记录分别显示）", secrets))
    for line in lines:
        console.print(terminal_text(line), markup=False, highlight=False, emoji=False)
    if info["can_recover_context"]:
        command = _resume_command(info["session_id"], sessions_dir, " --recover-context")
        console.print(command, markup=False, highlight=False, emoji=False, soft_wrap=True)
    if status == "model_length":
        notice = model_length_notice(request, info["session_id"], sessions_dir=sessions_dir,
                                     can_resume=info["can_try_resume"])
        console.print(terminal_text(redact(notice, secrets)), markup=False, highlight=False, emoji=False, soft_wrap=True)
    console.print(metrics_text(info.get("request_metrics", [])), markup=False)
    if info.get("request_metrics"):
        latest = info["request_metrics"][-1]
        console.print(f"最近请求指标 model={latest['model']} purpose={latest['purpose']} outcome={latest['outcome']}；保存选择={info.get('selected_model') or '启动配置'}", markup=False)
    executions = info.get("execution_metrics", [])
    if executions:
        item = executions[-1]
        elapsed = item["elapsed"]
        tps = f"{item['tokens_out'] / elapsed:.1f}" if elapsed else "?"
        console.print(f"最近执行片段 {elapsed:.1f}s 已报告 out={item['tokens_out']} 平均TPS={tps} tok/s（含工具等待；恢复片段单列）", markup=False)


def render_branch_info(info: dict, *, secrets: tuple[str, ...] = ()) -> None:
    for item in info["summaries"]:
        source = item["source"]
        model, text = item["model"], item["text"]
        if secrets:
            model, text = redact(model, secrets), redact(text, secrets)
        console.print(f"跨分支摘要 source={source['session_id']} messages=[{source['start']},{source['end']}) "
                      f"model={model} tokens in={item['tokens_in']} out={item['tokens_out']} "
                      f"usage_known={item['usage_known']}\n{text}", markup=False, highlight=False, emoji=False)
    result = info["result"]
    if result and result["error"]:
        reason = redact(result["error"], secrets) if secrets else result["error"]
        console.print(f"分支摘要未完成：{reason}；已报告 tokens in={result['tokens_in']} "
                      f"out={result['tokens_out']} usage_known={result['usage_known']}。", markup=False)
    elif info["source"] and not result:
        console.print("分支摘要尚未生成，可用 /branch-summary 重试。")


def render_tree(entries: list[dict], *, current_session_id: str | None = None) -> None:
    if not entries:
        console.print("暂无会话。")
        return
    by_id = {entry["session_id"]: entry for entry in entries}
    children = defaultdict(list)
    for entry in entries:
        parent = entry.get("parent_session_id")
        parent_entry = by_id.get(parent) if isinstance(parent, str) else None
        imported_from = entry.get("imported_from_session_id")
        # 早期分叉日志可能继承了父会话的导入标记。
        separate_import = imported_from and (
            parent_entry is None or imported_from != parent_entry.get("imported_from_session_id")
        )
        if separate_import or parent_entry is None:
            parent = None
        children[parent].append(entry)

    tree = Tree(Text("会话分支 · * 当前会话"))
    seen = set()
    root_ids = {entry["session_id"] for entry in children[None]}
    # 先展示正常根节点，再容纳缺少正常根节点的来源循环。
    for seed in [*children[None], *entries]:
        if seed["session_id"] in seen:
            continue
        cyclic = seed["session_id"] not in root_ids
        stack = [(seed, tree)]
        while stack:
            entry, parent_node = stack.pop()
            session_id = entry["session_id"]
            if session_id in seen:
                continue
            seen.add(session_id)
            mark = "* " if session_id == current_session_id else ""
            if entry.get("error"):
                label = f"{mark}{session_id} unreadable"
            else:
                name = json.dumps(entry["name"], ensure_ascii=False)
                status = json.dumps(entry["stop_reason"], ensure_ascii=False)
                label = f"{mark}{session_id} {name} steps={entry['step']} status={status}"
                if entry.get("delegated_from") and entry["delegated_from"] == entry.get("parent_session_id"):
                    label += " 子 Agent"
                if entry.get("parent_turn") is not None:
                    label += " 来源轮次=" + json.dumps(entry["parent_turn"])
                if entry.get("parent_message") is not None:
                    label += " 来源消息=" + json.dumps(entry["parent_message"])
                if entry.get("parent_node") is not None:
                    label += " 来源节点=" + json.dumps(entry["parent_node"])
                if entry.get("imported_from_session_id") and session_id in root_ids:
                    label += " 已导入"
                elif isinstance(entry.get("parent_session_id"), str) and entry["parent_session_id"] not in by_id:
                    label += " 来源不可见"
            if cyclic and parent_node is tree:
                label += " 来源循环"
            node = parent_node.add(Text(label))
            stack.extend((child, node) for child in reversed(children[session_id]))
    console.print(tree)


def render_history(entries: list[dict], *, messages: bool = False, nodes: bool = False) -> None:
    if not entries:
        console.print("暂无用户消息。" if messages else "暂无已完成的轮次。")
    for entry in entries:
        if nodes:
            label = {"edit": "可编辑原文", "continue": "可继续", "blocked": "不可选：批次中间或无安全快照"}[entry["mode"]]
            content = json.dumps(entry["text"][:180], ensure_ascii=False)
            console.print(f"node={entry['node']} role={entry['role']} {label} text={content}", markup=False, highlight=False, emoji=False)
            continue
        if messages:
            text = json.dumps(entry.get("display", entry["text"]), ensure_ascii=False)
            console.print(f"message={entry['message']} text={text}", markup=False, highlight=False, emoji=False)
            continue
        task = json.dumps(entry["task"], ensure_ascii=False)
        console.print(
            f"turn={entry['turn']} steps={entry['step']} task={task}",
            markup=False, highlight=False, emoji=False,
        )


def render_sessions(entries: list[dict]) -> None:
    if not entries:
        console.print("暂无会话。")
    for entry in entries:
        if entry.get("error"):
            console.print(f"{entry['session_id']} unreadable", markup=False)
            continue
        name = json.dumps(entry["name"], ensure_ascii=False)
        workspace = json.dumps(entry["workspace"], ensure_ascii=False)
        console.print(
            f"{entry['session_id']} name={name} workspace={workspace} "
            f"steps={entry['step']} stop_reason={entry['stop_reason']}",
            markup=False, highlight=False, emoji=False,
        )


def render_retention(plan: dict, *, action: str, dry_run: bool,
                     results: list[dict]) -> None:
    """展示保留期预览或逐会话结果；不展开会话正文。"""
    mode = "清理" if action == "purge" else "归档"
    scope = "已归档" if plan["archived"] else "活动"
    eligible = sum(entry["eligible"] for entry in plan["entries"])
    console.print(
        f"{mode}{'预览' if dry_run else '结果'}：保留期 {plan['older_than_days']} 天，"
        f"范围={scope}，候选 {eligible}，保护 {len(plan['entries']) - eligible}",
        markup=False, highlight=False, emoji=False,
    )
    outcome = {item["session_id"]: item for item in results}
    for entry in plan["entries"]:
        name = json.dumps(entry["name"], ensure_ascii=False)
        workspace = json.dumps(entry["workspace"], ensure_ascii=False)
        if not entry["eligible"]:
            console.print(
                f"保护 {entry['session_id']} reason={entry['reason']}",
                markup=False, highlight=False, emoji=False,
            )
        elif dry_run:
            console.print(
                f"可{mode} {entry['session_id']} name={name} workspace={workspace}",
                markup=False, highlight=False, emoji=False,
            )
        else:
            item = outcome.get(entry["session_id"])
            if item is None:
                reason = "文件已不存在或无法确认归档文件身份" if action == "purge" else "已不存在"
                console.print(f"跳过 {entry['session_id']} reason={reason}",
                              markup=False, highlight=False, emoji=False)
            elif item["ok"]:
                console.print(
                    f"已{mode} {entry['session_id']} name={name} workspace={workspace}",
                    markup=False, highlight=False, emoji=False,
                )
            else:
                console.print(f"失败 {entry['session_id']} reason={item['reason']}",
                              markup=False, highlight=False, emoji=False)
    if not dry_run:
        failed = sum(not item["ok"] for item in results)
        console.print(f"完成 {len(results) - failed}，失败 {failed}，跳过 {eligible - len(results)}",
                      markup=False, highlight=False, emoji=False)


ANSWER_ONLY_NOTICE = "模型未返回正文，正在禁用工具补答一次"
EMPTY_ANSWER_NOTICE = "模型未给出最终答复，本轮未完成。请先核对已有工具结果。"


def render_state(state: AgentState, *, show_content: bool = True, show_bash_results=False, expanded_tools=False) -> None:
    secrets = Config.export_secrets_from_env()
    if state.session_id:
        console.print(f"session_id={state.session_id}", markup=False)
    console.print(f"stop_reason={field_text(redact(state.stop_reason, secrets))} steps={state.step}", markup=False)
    if state.stop_reason == "model_empty_answer":
        console.print(EMPTY_ANSWER_NOTICE)
    if state.stop_reason == "context_overflow" and state.context_error:
        console.print(terminal_text(redact(state.context_error, secrets)), markup=False, highlight=False, emoji=False)
    if state.stop_reason == "context_overflow" and any(m.get("images") for m in state.messages):
        count = sum(len(m.get("images") or ()) for m in state.messages)
        console.print(
            f"当前会话含 {count} 张图片；本地按每张 {IMAGE_TOKEN_ESTIMATE} token 估算输入。"
            "可减少图片张数或改用更小的图片，或提高 AGENT_CONTEXT_TOKEN_BUDGET。",
            markup=False, highlight=False, emoji=False,
        )
    console.print(f"tokens in={state.tokens_in} out={state.tokens_out}")
    if show_bash_results:
        calls = {c["id"]: c["function"] for m in state.messages for c in m.get("tool_calls", [])}
        for message in state.messages:
            call = calls.get(message.get("tool_call_id"), {})
            if message.get("role") != "tool" or call.get("name") != "bash":
                continue
            body = terminal_text(redact(message.get("content", ""), secrets))
            status = body.split("\n", 1)[0]
            warning = ""
            if body.endswith("]") and "\n[输出已截断" in body:
                body, warning = body.rsplit("\n[输出已截断", 1)
                warning = "[输出已截断" + warning
            if not expanded_tools:
                wrapped = Text(body).wrap(console, max(1, console.width), overflow="fold")
                if len(wrapped) > 5:
                    body = f"…（此前省略 {len(wrapped)-5} 个显示行）\n" + "\n".join(line.plain for line in wrapped[-5:])
                    if "exit_code=" in status:
                        body = status + "\n" + body
            arguments = terminal_text(redact(call.get("arguments", ""), secrets))
            if not expanded_tools:
                arguments = tool_preview(arguments, console.width, lines=3)
            console.print("[Bash 最终结果]\n" + arguments + "\n" + body + ("\n" + warning if warning else ""), markup=False, highlight=False, emoji=False)

    if not show_content or not state.finished or not state.messages:
        return
    last = state.messages[-1]
    if last.get("role") != "assistant" or last.get("tool_calls"):
        return

    content = redact(last.get("content"), secrets)
    reasoning = redact(last.get("reasoning_content"), secrets)
    if isinstance(reasoning, str) and reasoning.strip():
        thinking = "[thinking · 接口返回]\n" + terminal_text(reasoning)
        status_console.print(Text(thinking, style="dim italic") if console.is_terminal else thinking,
                             markup=False, highlight=False, emoji=False)
    if isinstance(content, str) and content.strip():
        status_console.print("[正文]", markup=False)
        console.print()
        console.print(SafeMarkdown(terminal_text(content), hyperlinks=False) if console.is_terminal else terminal_text(content),
                      markup=False, highlight=False, emoji=False)


def render_turn_diagnostics(event: RunEvent, status=None) -> None:
    if event.kind != "turn_start":
        return
    for key, label in (("skill_diagnostics", "技能"), ("extension_diagnostics", "扩展")):
        for diagnostic in event.data.get(key, ()):
            line = f"[{label}] {field_text(str(diagnostic))}"
            if status is None:
                console.print(line, markup=False, highlight=False)
            else:
                status(line)


class StreamRenderer:
    """仅消费事件；不修改运行状态或执行存储操作。"""

    def __init__(self, model: str, *, verbose_tools: bool = False, chat_status=None, ui=None) -> None:
        config = getattr(chat_status, "config", None)
        self._secrets = (*known_keys(config), *Config.export_secrets_from_env())
        self._guard = DeltaGuard(self._secrets)
        self.model = model
        self.verbose_tools = verbose_tools
        self.message_index: int | None = None
        self.complete = False
        self.line_open = False
        self.chat_status = chat_status
        self.section: str | None = None
        self.transcript = getattr(chat_status, "transcript", None)
        self.live = None
        if self.transcript is None and console.is_terminal and not console.is_dumb_terminal:
            self.transcript = Transcript(verbose=verbose_tools, ui=ui)
            self.live = Live(console=console, auto_refresh=False, vertical_overflow="crop")
        self.visual_message = False
        self._next_frame = 0.0
        self._pending_frame = None

    def visual_event(self, event):
        data = event.data
        view = self.transcript
        if event.kind in ("text_delta", "reasoning_delta"):
            first = view.committed == len(view.blocks) or view.blocks[-1].get("key") != (event.kind, data["message_index"])
            view.delta(event.kind, data["text"], data["message_index"])
            self.message_index = data["message_index"]
            self.complete = False
            self.visual_message = True
            if self.live is not None and not first:
                delay = self._next_frame - monotonic()
                if delay > 0:
                    if self._pending_frame is None:
                        try:
                            loop = asyncio.get_running_loop()
                        except RuntimeError:
                            return
                        self._pending_frame = loop.call_later(delay, self._refresh)
                    return
        elif event.kind == "message_end":
            self.complete = True
        elif event.kind in ("tool_start", "tool_update", "tool_end"):
            view.tool({**data, "display_id": f"{event.run_id}:{event.step}:{data['tool_call_id']}"},
                      ended=event.kind == "tool_end")
        elif event.kind == "run_start":
            view.notice(f"准备上下文 · model={data.get('model', self.model)}")
        elif event.kind == "turn_start":
            label = ANSWER_ONLY_NOTICE if data.get("answer_only") else "等待模型"
            view.notice(f"{label} · step={event.step}")
        elif event.kind == "retry_wait":
            view.notice(f"模型重试 {data['attempt']}/{data['max_retries']} · {data['delay']:.1f}s 后重试 · {data['reason']} · Ctrl+C 可取消")
        elif event.kind == "retry_end":
            view.notice("模型重试：" + data["outcome"])
        elif event.kind == "error":
            view.notice(EMPTY_ANSWER_NOTICE if data["stop_reason"] == "model_empty_answer"
                        else f"运行错误 · {data['stop_reason']}")
            if data.get("http_status") == 401:
                view.notice("HTTP 401 · 当次认证被拒绝，请核对凭据与端点。")
        elif event.kind == "run_end":
            if self.message_index is not None and not self.complete:
                view.notice("未完成输出：上方分片未保存为完整消息。")
            label = {"requires_approval": "等待审批", "approved": "已处理获批请求"}.get(data["stop_reason"], "运行结束")
            view.notice(f"{label} · {data['stop_reason']} · " + ("已保存" if data['persisted'] else "未确认写入"))
        if self.live is not None:
            self._refresh()

    def _cancel_frame(self):
        if self._pending_frame is not None:
            self._pending_frame.cancel()
            self._pending_frame = None

    def _refresh(self):
        self._cancel_frame()
        self.live.start()
        lines = self.transcript.live_lines(console.width, max(1, console.height - 3))
        self.live.update(Text.from_ansi("\n".join(lines)), refresh=True)
        self._next_frame = monotonic() + 0.05

    def close(self) -> None:
        self._cancel_frame()
        if self.live is not None:
            self.live.update(self.transcript.renderable(console.width), refresh=False)
            self.live.stop()
            self.transcript.commit()
        if self.line_open:
            (status_console if self.section == "reasoning_delta" else console).print()
            self.line_open = False

    def status(self, text: str) -> None:
        text = terminal_text(redact(text, self._secrets))
        if self.transcript is not None and self.transcript.full_screen:
            self.transcript.notice(text)
            return
        self.close()
        status_console.print(text, markup=False, highlight=False, emoji=False, soft_wrap=True)

    def __call__(self, event: RunEvent) -> None:
        for safe in self._guard.feed(event):
            data = safe.data.copy()
            for key in ("model", "arguments", "text", "reason", "step_description"):
                if key in data:
                    data[key] = redact(data[key], self._secrets)
            for key in ("tool_name", "tool_call_id"):
                if key in data:
                    data[key] = field_text(redact(data[key], self._secrets))
            if (reason := data.get("stop_reason")) and reason.startswith("model_"):
                data["stop_reason"] = field_text(redact(reason, self._secrets))
            if result := data.get("result"):
                data["result"] = replace(result, content=redact(result.content, self._secrets),
                                         meta=redact(result.meta, self._secrets))
            self._display(replace(safe, data=data))

    def _display(self, event: RunEvent) -> None:
        render_turn_diagnostics(event, self.status)
        if self.chat_status is not None:
            self.chat_status.observe(event)
            if event.kind == "tool_end" and getattr(self.chat_status, "plugin_ui", None):
                self.chat_status.plugin_ui.render(event.data)
        if self.transcript is not None:
            self.visual_event(event)
            return
        data = event.data
        if event.kind == "run_start":
            self.model = data.get("model", self.model)
            self.status(f"[准备上下文] model={self.model} session_id={event.session_id}")
        elif event.kind == "turn_start":
            for path in data.get("rule_files", ()):
                self.status(f"[项目规则] {path}")
            label = ANSWER_ONLY_NOTICE if data.get("answer_only") else "等待模型"
            self.status(f"[{label}] step={event.step}")
        elif event.kind in ("text_delta", "reasoning_delta"):
            self.message_index = data["message_index"]
            self.complete = False
            if self.section != event.kind:
                self.status("[正文]" if event.kind == "text_delta" else "[thinking · 接口返回]")
                self.section = event.kind
            text = terminal_text(data["text"])
            target = console if event.kind == "text_delta" else status_console
            target.print(text, end="", markup=False, highlight=False, emoji=False, soft_wrap=True)
            if text:
                self.line_open = not text.endswith("\n")
        elif event.kind == "message_end":
            self.complete = True
            self.close()
            self.section = None
        elif event.kind == "tool_start":
            label = "工具跳过" if data["skipped"] else "执行工具"
            args = data["arguments"]
            if data["tool_name"].startswith("mcp__"):
                args = mcp_arguments(args, Config.export_secrets_from_env())
                if not data["skipped"]:
                    label = "MCP 请求"
            args = terminal_text(args)
            if not self.verbose_tools:
                args = tool_preview(args, status_console.width, lines=3)
            self.status(f"[{label}] {data['tool_name']} id={data['tool_call_id']} {args}")
        elif event.kind == "retry_wait":
            self.status(f"[模型重试] {data['attempt']}/{data['max_retries']} · {data['delay']:.1f}s · {data['reason']} · Ctrl+C 可取消")
        elif event.kind == "retry_end":
            self.status("[模型重试] " + data["outcome"])
        elif event.kind == "tool_update":
            self.status(f"[工具输出] {data['tool_name']}\n{terminal_text(data['result'].content)}")
        elif event.kind == "tool_end":
            result = data["result"]
            if result is None:
                self.status(f"[工具中断] {data['tool_name']}：结果未确认保存，请核对会话状态。")
                return
            label = ("工具跳过" if data["skipped"] else
                     "待审批·未执行" if result.meta.get("requires_approval") else
                     "工具超时" if result.meta.get("timed_out") else
                     "工具完成" if result.ok else "工具失败")
            content = result.to_message()
            if data["tool_name"] == "bash" and "output" in result.meta:
                body, warnings = bash_output(result.meta, status_console.width, expanded=self.verbose_tools)
                content = body + ("\n" + warnings if warnings else "")
            else:
                content = terminal_text(content) if self.verbose_tools else tool_preview(content, status_console.width)
            self.status(f"[{label}] {data['tool_name']} id={data['tool_call_id']} {data['elapsed']:.2f}s\n{content}")
        elif event.kind == "error":
            self.status(f"[运行错误] {data['stop_reason']}")
            if data.get("http_status") == 401:
                self.status("HTTP 401：当次认证被拒绝。用 credentials 检查来源，再核对凭据与端点。")
            elif data.get("http_status") == 403:
                self.status("HTTP 403：接口拒绝访问。用 /model 查看已配置候选，/model 名称 切换后 /resume；同站模型也可能被拒绝。未自动重试。")
        elif event.kind == "run_end":
            if self.message_index is not None and not self.complete:
                self.status("[未完成正文] 上方分片未保存为完整消息。")
            saved = "已保存" if data["persisted"] else "本次未确认写入"
            self.status(f"[运行结束] stop_reason={data['stop_reason']}；{saved}")

    def finish(self, state: AgentState) -> None:
        if self.transcript is not None:
            self.close()
            if self.transcript.full_screen:
                return
            if self.visual_message:
                if self.live is not None:
                    render_state(state, show_content=False)
                return
        self.close()
        streamed_final = self.complete and self.message_index == len(state.messages) - 1
        render_state(state, show_content=not streamed_final)
        if self.chat_status is not None and self.chat_status.last_run:
            console.print(self.chat_status.last_run + "（含工具与等待；恢复后为本次片段）", markup=False)
            console.print("本次 " + metrics_text(self.chat_status.metrics[self.chat_status.metric_offset:]), markup=False)


def render_not_implemented(exc: NotImplementedError) -> None:
    message = redact(str(exc), Config.export_secrets_from_env())
    console.print("尚未实现：" + terminal_text(message), style="yellow", markup=False)
    console.print("先实现 src/agent_core/loop.py 的最小闭环，见 README 的实现顺序。")


def render_error(exc: Exception, *, redact_credentials: bool = True, stderr: bool = False) -> None:
    message = str(exc)
    if redact_credentials:
        message = redact(message, Config.export_secrets_from_env())
    output = status_console if stderr else console
    output.print(terminal_text(message), style="red", markup=False, highlight=False, emoji=False)
