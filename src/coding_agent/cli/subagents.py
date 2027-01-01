"""普通与全屏 Chat 共用分页文本，正文来自同一份脱敏结果。"""

import json

from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.runtime import deliver_child, deliver_group, list_groups, stop_group
from coding_agent.host.session.export import known_keys, redact
from coding_agent.host.disk import run_disk
from coding_agent.host.subagent_roles import check_model, load_role, role_names

PAGE_SIZE = 1600
ROLE_LABELS = {"explore": "检索代码", "plan": "规划方案", "review": "审查代码",
               "coding": "实现改动", "test": "编写与运行测试"}
STATUS = {"running": "运行中", "waiting_approval": "等待审批", "done": "已完成",
          "failed": "失败", "timed_out": "超时", "cancelled": "已取消", "unknown": "状态无法确认"}


def summary(row):
    elapsed = row["elapsed_ms"]
    duration = "耗时未知" if elapsed is None else f"{elapsed} ms"
    pending = "、".join(row["pending_tools"]) or "无"
    delivered = {True: "已交付", False: "未交付", None: "交付未知"}[row["delivered"]]
    ready = "可续聊" if row["reusable"] else "不可续聊"
    source = {"explicit": "指定", "role": "角色", "parent": "父会话"}[row["model_source"]]
    return (f'{row["child_session_id"]} · {STATUS[row["status"]]} · {duration} · {delivered}\n'
            f'角色 {row["role"] or "默认"} · 模型 {row["model"] or "未知"}（{source}） · '
            f'推理 {row["reasoning_effort"] or "默认"}\n'
            f'第 {row["turn"]}/{row["turn_count"]} 轮 · {ready}\n'
            f'停止原因 {row["stop_reason"] or "未知"} · 未决工具 {pending}')


def describe(args, config):
    if args == ["roles"]:
        rows = []
        for name in role_names(config):
            try:
                role = load_role(config, name)
                detail = f'{"只读" if role.read_only else "按授权"} · {role.model or "跟随父模型"}'
            except (ValueError, OSError):
                detail = "配置无效"
            rows.append(f"{name} · {ROLE_LABELS.get(name, '自定义')} · {detail}")
        return "\n".join(rows) or "没有启用的角色。"
    if len(args) == 2 and args[0] == "role":
        role = load_role(config, args[1])
        return (f'{role.name} · {ROLE_LABELS.get(role.name, "自定义")} · '
                f'{"只读" if role.read_only else "按授权"} · {role.model or "跟随父模型"}\n'
                f'推理 {role.effort or "沿用模型设置"} · 请求上限 {role.max_model_requests or "沿用父级"}'
                f' · 工具调用上限 {role.max_tool_calls or "沿用父级"}\n'
                f'角色允许工具（仍受父级限制） {", ".join(role.tools) or "无"}')
    if args == ["models"]:
        rows = []
        for name in config.model_catalog:
            try:
                check_model(config, name, config.endpoint_id)
            except ValueError:
                continue
            rows.append(name + (" · 当前父模型" if name == config.model else ""))
        return "\n".join(rows) or "没有获准的子 Agent 模型。"
    raise ValueError("用法：/subagents roles、role 名称、models")


def group_items(args):
    agents = interface("builtin.agents")
    try:
        items = json.loads(args[2]) if len(args) == 3 else None
    except (ValueError, RecursionError):
        items = None
    if not isinstance(items, list):
        raise ValueError('用法：/subagents group start [{"item_id":"map","role":"explore","task":"定位入口"},'
                         '{"item_id":"risk","role":"review","task":"审查风险"}]')
    agents.validate_items(items)
    return items


def group_summary(group, *, details=False):
    delivery = "已交付" if group["delivered"] else "未交付"
    reason = f' · {group["reason"]}' if group["reason"] else ""
    rows = [f'任务组 {group["group_id"]} · {group["status"]}{reason} · {delivery}']
    for item in group["items"]:
        elapsed = item["elapsed_ms"]
        rows.append(f'{item["item_id"]} · {item["role"]} · {item["model"]} · {item["status"]} · '
                    f'{item["stop_reason"] or "—"} · {elapsed if elapsed is not None else "—"} ms · '
                    f'{item["evidence"] or item["child_session_id"]}')
        if details and item["body"]:
            rows.append(item["body"][:PAGE_SIZE])
            if len(item["body"]) > PAGE_SIZE:
                rows.append(f'后续内容见 /subagents turn {item["child_session_id"]} 1 2')
    return "\n".join(rows)


async def manage(args, store, parent, config, extensions, *, running=False):
    subagent = interface("builtin.subagent")
    secrets = (config.api_key, *known_keys(config), *config.export_secrets_from_env())
    if args and args[0] in ("roles", "role", "models"):
        return redact(await run_disk(describe, args, config), secrets)
    if not parent:
        raise ValueError("请先打开父会话。")
    if args[:1] == ["group"]:
        if args[1:2] == ["stop"] and len(args) in (3, 4):
            stopped = await stop_group(store, parent, *args[2:])
            return "已停止并完成清理。" if stopped else "当前聊天中没有该活动组或成员。"
        if args[1:2] == ["deliver"] and len(args) == 3 and not running:
            saved = await deliver_group(parent, args[2], config, store=store, extension_runtime=extensions)
            return "任务组已补交。" if saved else "任务组已交付，无需重复追加。"
        if len(args) == 1 or len(args) == 3 and args[1] == "show":
            groups = await list_groups(parent, config, store=store, group_id=args[2] if len(args) == 3 else None)
            return "\n".join(group_summary(g, details=len(args) == 3) for g in groups) or "当前会话暂无任务组。"
        raise ValueError("用法：/subagents group [start JSON | show 组ID | stop 组ID [成员] | deliver 组ID]")
    if len(args) == 3 and args[0] == "steer" and running:
        subagent.queue_steering(store, parent, args[1], args[2])
        return "已排队调整子任务，在下一安全边界生效。"
    if len(args) == 2 and args[0] == "stop":
        stopped = await subagent.stop_child(store, parent, args[1])
        return "子任务已停止，清理结束。" if stopped else "当前聊天中没有该活动子任务。"
    if len(args) == 2 and args[0] == "deliver":
        if running:
            raise ValueError("请等待父任务停止后再补交。")
        sent = await deliver_child(parent, args[1], config, store=store, extension_runtime=extensions)
        if sent and (await run_disk(store.load, parent)).finished:
            return "定向追问结果已补交，可继续发送消息。"
        return "结果已补交，可用 /resume 继续父任务。" if sent else "结果已交付，无需重复追加。"
    turn = None
    if args[:1] == ["show"]:
        if len(args) not in (2, 3) or len(args) == 3 and not args[2].isdecimal():
            raise ValueError("用法：/subagents show ID [页码]")
        args = args[1:]
    elif args[:1] == ["turn"] and len(args) in (3, 4) and args[2].isdecimal():
        turn = int(args[2])
        args = [args[1], *args[3:]]
    if len(args) > 2 or (len(args) == 2 and not args[1].isdecimal()):
        raise ValueError("用法：/subagents [ID [页码] | turn ID 轮次 [页码] | stop ID | deliver ID | send/steer/follow ID 消息]")
    rows = await subagent.list_children(store, parent, args[0] if args else None, secrets=secrets, turn=turn)
    for row in rows:
        # 正文、变更和检查已在分页前过滤。日志中的自由文本也必须过滤。
        for field in ("call_id", "stop_reason", "pending_tools"):
            row[field] = redact(row[field], secrets)
        session, _, node = (row["evidence"] or "").partition("#")
        if session != row["child_session_id"] or not node.isdecimal():
            row["evidence"] = redact(row["evidence"], secrets)
    if not args:
        return "\n".join(map(summary, rows)) or "当前会话暂无子任务。"
    row, = rows
    page = int(args[1]) if len(args) == 2 else 1
    body = row["body"] or "未知"
    pages = (len(body) + PAGE_SIZE - 1) // PAGE_SIZE
    if not 1 <= page <= pages:
        raise ValueError(f"页码应为 1 至 {pages}。")
    return "\n".join([summary(row), f'调用 {row["call_id"] or "未知"}',
                      f'最近变更 {row["changes"] or "未知"}', f'最近检查 {row["tests"] or "未知"}',
                      f'证据 {row["evidence"] or "未知"}', f'未解决项 {row["unresolved"] or "未知"}',
                      f"正文 {page}/{pages}", body[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]])
