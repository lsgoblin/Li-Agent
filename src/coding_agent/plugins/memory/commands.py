"""两种 Chat 共用的项目记忆命令。只有本地用户输入能持有确认码。"""

import asyncio
from dataclasses import dataclass
import json
from secrets import token_hex
from time import monotonic

from . import project as memory
from coding_agent.host.disk import run_disk
from coding_agent.host.session.export import redact, safe_text
from .notes import NoteError
from coding_agent.host.safety import project_only
from .api import Proposal, extract, forget, propose, recall, resolve
from coding_agent.host.presets import apply_preset
from ...plugin_runtime.discovery import configured

USAGE = """项目长期记忆用法（需启用 builtin.memory 并授权当前项目，先打开持久会话）
/memory list 或 /memory recall [关键词]　查看全部或召回最近 5 条
/memory propose 所选文本　预览新增或同主题差异
/memory replace ID 新文本　预览合并后的完整文本
/memory forget 精确文本 或 /memory forget-id ID　预览遗忘
/memory confirm 确认码 [keep | replace ID]　按预览确认，5 分钟有效
/memory reject　丢弃候选
/memory auto on|off　仅本会话自动建议，默认关闭，不会自动写入"""
TTL = 300


@dataclass(frozen=True)
class Pending:
    proposal: Proposal
    turn: int
    code: str
    expires: float


def _line(note):
    return f"{note.id}  {json.dumps(note.text, ensure_ascii=False)}"


def _preview(notes, proposal, turn, state, config):
    if proposal is None:
        return "该记忆已不存在，未写入。"
    if proposal.action == "duplicate":
        return f"已有相同记忆 {proposal.targets[0]}，未写入。"
    action = {"add": "新增", "choose": "相近记忆，请核对", "replace": "替换", "forget": "遗忘"}[proposal.action]
    project = safe_text(redact(str(config._bound_root), memory.secrets(config)))
    lines = [f"{project} · 版本 {notes.revision} · 第 {turn} 轮 · {action}（未写入）"]
    lines.extend("原文  " + _line(n) for n in notes.entries if n.id in proposal.targets)
    if proposal.text:
        lines.append("新文  " + json.dumps(proposal.text, ensure_ascii=False))
    code = token_hex(4)
    state["pending"] = Pending(proposal, turn, code, monotonic() + TTL)
    confirm = f"/memory confirm {code}"
    if proposal.action == "choose":
        lines.append(f"保留两条用 {confirm} keep，替换用 {confirm} replace ID")
    else:
        lines.append("确认用 " + confirm)
    lines.append("5 分钟内有效，取消用 /memory reject。")
    return "\n".join(lines)


def _conflict(notes, proposal):
    # 不回显可能已被遗忘的候选或旧正文。
    if proposal.text and any(n.text == proposal.text for n in notes.entries):
        difference = "新文已存在"
    elif proposal.targets:
        current = [n for n in notes.entries if n.id in proposal.targets]
        if len(current) == 1:
            value = current[0].text
            excerpt = value[:40] + ("…" if len(value) > 40 else "")
            difference = "目标现为 " + json.dumps(excerpt, ensure_ascii=False)
        else:
            difference = f"仍有 {len(current)} 条原目标，请用 /memory list 核对" if current else "原目标已不存在"
    else:
        difference = f"当前有 {len(notes.entries)} 条记忆"
    return NoteError(f"记忆版本冲突（{proposal.version[0]} → {notes.revision}），{difference}，请重新预览。")


def _confirm(config, session_id, pending, arg, check):
    code, _, choice = arg.partition(" ")
    if not pending or pending.code != code or monotonic() >= pending.expires:
        raise NoteError("确认码无效或已过期，请重新预览。")
    proposal = pending.proposal

    def verify():
        check()
        if monotonic() >= pending.expires:
            raise NoteError("候选已过期，请重新预览。")

    def change(notes):
        if notes.version != proposal.version:
            check()
            raise _conflict(notes, proposal)
        return resolve(notes, proposal, choice.strip(), session_id=session_id, turn=pending.turn)

    saved = memory.update(config, change, verify)
    result = "已遗忘" if proposal.action == "forget" else "已保存"
    return f"{result}项目记忆，版本 {saved['revision']}。"


def _command(raw, config, state, snapshot, check, automatic):
    users = [m for m in snapshot.state.messages if m["role"] == "user"]
    turn = len(users)
    pending = state.pop("pending", None)
    if automatic:
        if (not snapshot.state.finished or snapshot.state.stop_reason != "done"
                or turn <= state.get("auto", turn)):
            return ""
        state["auto"] = turn
        if users[-1] != {"role": "user", "content": raw}:
            return ""
        text = extract(raw, memory.secrets(config))
        if not text:
            return ""
        action = "propose"
    else:
        action, _, text = raw.strip().partition(" ")
        text = text.strip()
    if action == "confirm":
        return _confirm(config, snapshot.state.session_id, pending, text, check)
    if action in ("reject", "cancel") and not text:
        return "已丢弃候选，未写入。"
    if action == "auto" and text in ("on", "off"):
        if text == "on":
            state["auto"] = turn
            return "已开启本会话自动建议，写入仍需本人确认。"
        state.pop("auto", None)
        return "已关闭自动建议并丢弃候选。"
    notes = memory.load(config)
    if (action == "list" and not text) or action in ("search", "recall"):
        if pending and pending.expires > monotonic() and pending.proposal.version == notes.version:
            state["pending"] = pending
        rows = notes.matching() if action == "list" else recall(notes, text)
        return f"项目记忆 · 版本 {notes.revision}\n" + ("\n".join(map(_line, rows)) or "暂无匹配记忆。")
    if action in ("propose", "save", "replace") and text:
        target = None
        if action == "replace":
            target, _, text = text.partition(" ")
        candidate = propose(notes, text, replace_id=target, secrets=memory.secrets(config))
    elif action in ("forget", "forget-id") and text:
        candidate = forget(notes, text, by_id=action == "forget-id")
    else:
        raise NoteError("参数无效，请输入 /memory 查看用法。")
    return _preview(notes, candidate, turn, state, config)


def _manage(raw, config, store, session_id, state, automatic, cancelled):
    if not session_id or store is None:
        raise NoteError("请先打开持久会话。")
    with store.claim(session_id):
        snapshot = store.snapshot(session_id)
        header = snapshot.header
        if (header.get("workspace") != str(config._bound_workspace) or header.get("delegated_from")
                or header.get("plan_mode") or snapshot.pending or project_only(snapshot.state.messages)):
            raise NoteError("会话工作区或权限不允许管理记忆。")
        config = apply_preset(config, header.get("preset"))
        binding = (store.root, session_id, memory.authorization(config))
        if state and state.get("binding") != binding:
            raise NoteError("项目、会话或授权已变化，请重新预览。")

        def check():
            if cancelled() or memory.authorization(config) != binding[2]:
                raise NoteError("操作已取消或记忆授权已变化。")

        result = _command(raw, config, state, snapshot, check, automatic)
        check()
        if "pending" in state or "auto" in state:
            state["binding"] = binding
        else:
            state.clear()
        return result


def _expire(state, code):
    pending = state.get("pending")
    if pending and pending.code == code:
        del state["pending"]
        if "auto" not in state:
            state.pop("binding", None)


async def _run(raw, config, store, session_id, temporary, state, automatic):
    if temporary:
        state.clear()
        if automatic:
            return ""
        raise NoteError("临时会话不管理长期记忆。")
    if "busy" in state:
        raise NoteError("记忆操作进行中，请稍后再试。")
    local = state.copy()
    state.clear()
    marker = state["busy"] = object()
    task = asyncio.current_task()

    def cancelled():
        return task.cancelling() or state.get("busy") is not marker

    try:
        result = await run_disk(_manage, raw, config, store, session_id, local, automatic, cancelled)
        if cancelled():
            return ""
        state.update(local)
        if pending := state.get("pending"):
            # 定时器只持有短码，拒绝或关闭 Chat 后不再引用候选正文。
            asyncio.get_running_loop().call_later(pending.expires - monotonic(), _expire, state, pending.code)
        return result
    except NoteError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise NoteError("记忆操作失败，请核对会话、授权与当前版本。") from None
    finally:
        if state.get("busy") is marker:
            del state["busy"]


async def manage(raw_arg: str, *, config, store, session_id, temporary: bool, state: dict) -> str:
    if config is not None and not configured(config, memory.ID):
        state.clear()
        raise NoteError(f"{memory.ID} 未启用")
    if not raw_arg.strip():
        return USAGE
    return await _run(raw_arg, config, store, session_id, temporary, state, False)


async def after_turn(raw_user: str, *, config, store, session_id, temporary: bool, state: dict) -> str:
    """只由前台 Chat 在本次普通输入结束、释放会话锁后调用，传入展开前的原文。"""
    if "auto" not in state:
        return ""
    return await _run(raw_user, config, store, session_id, temporary, state, True)



def operations(config):
    return memory.operations(config)


def prompt_current(config, preview):
    return memory.prompt_current(config, preview)
