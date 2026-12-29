"""普通与全屏 Chat 共用分页文本，正文来自同一份脱敏结果。"""

from ..app import deliver_child
from ..core.export import known_keys, redact
from ..core.disk import run_disk
from ..features.subagent import list_children, queue_steering, stop_child

PAGE_SIZE = 1600
STATUS = {"running": "运行中", "waiting_approval": "等待审批", "done": "已完成",
          "failed": "失败", "timed_out": "超时", "cancelled": "已取消", "unknown": "状态无法确认"}


def summary(row):
    elapsed = row["elapsed_ms"]
    duration = "耗时未知" if elapsed is None else f"{elapsed} ms"
    pending = "、".join(row["pending_tools"]) or "无"
    delivered = {True: "已交付", False: "未交付", None: "交付未知"}[row["delivered"]]
    ready = "可续聊" if row["reusable"] else "不可续聊"
    return (f'{row["child_session_id"]} · {STATUS[row["status"]]} · {duration} · {delivered}\n'
            f'第 {row["turn"]}/{row["turn_count"]} 轮 · {ready}\n'
            f'停止原因 {row["stop_reason"] or "未知"} · 未决工具 {pending}')


async def manage(args, store, parent, config, extensions, *, running=False):
    if not parent:
        raise ValueError("请先打开父会话。")
    if len(args) == 3 and args[0] == "steer" and running:
        queue_steering(store, parent, args[1], args[2])
        return "已排队调整子任务，在下一安全边界生效。"
    if len(args) == 2 and args[0] == "stop":
        stopped = await stop_child(store, parent, args[1])
        return "子任务已停止，清理结束。" if stopped else "当前聊天中没有该活动子任务。"
    if len(args) == 2 and args[0] == "deliver":
        if running:
            raise ValueError("请等待父任务停止后再补交。")
        sent = await deliver_child(parent, args[1], config, store=store, extension_runtime=extensions)
        if sent and (await run_disk(store.load, parent)).finished:
            return "定向追问结果已补交，可继续发送消息。"
        return "结果已补交，可用 /resume 继续父任务。" if sent else "结果已交付，无需重复追加。"
    turn = None
    if args[:1] == ["turn"] and len(args) in (3, 4) and args[2].isdecimal():
        turn = int(args[2])
        args = [args[1], *args[3:]]
    if len(args) > 2 or (len(args) == 2 and not args[1].isdecimal()):
        raise ValueError("用法：/subagents [ID [页码] | turn ID 轮次 [页码] | stop ID | deliver ID | send/steer/follow ID 消息]")
    secrets = (config.api_key, *known_keys(config), *config.export_secrets_from_env())
    rows = await list_children(store, parent, args[0] if args else None, secrets=secrets, turn=turn)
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
