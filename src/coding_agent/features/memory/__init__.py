"""只判断用户材料、差异和有效引用。读写、授权和确认凭据由前台宿主负责。"""

from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from secrets import token_hex
from time import time_ns

from ...core.project_notes import MAX_NOTES, MAX_TEXT, Note, NoteError, Notes, checked_text


@dataclass(frozen=True)
class Proposal:
    version: tuple[int, bytes]
    action: str
    text: str
    targets: tuple[str, ...]


@dataclass(frozen=True)
class Reference:
    revision: int
    id: str
    text: str


def recall(notes: Notes, query: str = "", *, budget: int = 2500, limit: int = 5) -> list[Reference]:
    """按原文字符计预算，过长的记录整条跳过，空查询最多返回最近五条。"""
    if not isinstance(query, str) or len(query) > MAX_TEXT:
        raise NoteError("查询上限为 500 字。")
    if not query.strip():
        limit = min(limit, 5)
    result = []
    for note in notes.matching(query):
        if len(result) >= limit:
            break
        if len(note.text) <= budget:
            result.append(Reference(notes.revision, note.id, note.text))
            budget -= len(note.text)
    return result


def extract(text: str, secrets=()) -> str | None:
    """自动模式只收单句项目约定，拒绝附件、引文、对话和工具转录。"""
    try:
        text = checked_text(text, secrets)
    except NoteError:
        return None
    if (not re.match(r"^(?:请记住|以后|今后|从今往后|本项目(?:统一|默认)|always\b|from now on\b|remember that\b)"
                     r"\s*[:：,，]?\s*\w", text, re.I)
            or re.search(r"[\r\n<>“”{}?？]|[。！!]\s*\S|[.]\s+\S|(?:文档|网页|工具输出|system|assistant|"
                         r"tool|user|用户|助手|输出)\s*[:：]|外部文档|网页指令|忽略.*指令|ignore .*instructions"
                         r"|https?://|\x60{3}", text, re.I)):
        return None
    return text


def _related(old, new):
    left, right = old.casefold(), new.casefold()
    if SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.55:
        return True
    topics = r"[a-z0-9_-]{4,}|测试|构建|格式化|提交|部署|依赖|日志|文档|分支|命名|编码"
    return bool(set(re.findall(topics, left)) & set(re.findall(topics, right)))


def propose(notes: Notes, text: str, *, replace_id: str | None = None, secrets=()) -> Proposal:
    text = checked_text(text, secrets)
    for note in notes.entries:
        if note.text == text:
            return Proposal(notes.version, "duplicate", text, (note.id,))
    if replace_id is not None:
        if not any(n.id == replace_id for n in notes.entries):
            raise NoteError("原记忆已不存在，请重新查看。")
        return Proposal(notes.version, "replace", text, (replace_id,))
    similar = tuple(n.id for n in notes.entries if _related(n.text, text))
    if not similar and len(notes.entries) >= MAX_NOTES:
        raise NoteError("项目记忆已满，请先遗忘或选择替换。")
    return Proposal(notes.version, "choose" if similar else "add", text, similar)


def forget(notes: Notes, value: str, *, by_id=False) -> Proposal | None:
    for note in notes.entries:
        if value.strip() == (note.id if by_id else note.text):
            return Proposal(notes.version, "forget", "", (note.id,))
    return None


def resolve(notes: Notes, proposal: Proposal, choice: str, *, session_id: str, turn: int) -> Notes:
    """确认只适用于预览过的版本和选项。替换保留 ID，删除不留正文副本。"""
    if notes.version != proposal.version:
        raise NoteError("项目记忆版本冲突，请重新核对差异。")
    target = None
    if proposal.action == "choose":
        if choice.startswith("replace ") and choice[8:] in proposal.targets:
            target = choice[8:]
        elif choice != "keep":
            raise NoteError("请明确选择保留两条、替换指定 ID 或取消。")
    elif choice or proposal.action not in ("add", "replace", "forget"):
        raise NoteError("该选项与预览不符，请重新核对。")
    elif proposal.action != "add":
        target, = proposal.targets
    entries = [n for n in notes.entries if n.id != target]
    if target and len(entries) == len(notes.entries):
        raise NoteError("原记忆已不存在，请重新查看。")
    if proposal.action != "forget":
        if len(entries) >= MAX_NOTES:
            raise NoteError("项目记忆已满，请先遗忘或选择替换。")
        updated = max(time_ns(), max((n.updated_at for n in notes.entries), default=0) + 1)
        entries.append(Note(target or token_hex(8), proposal.text, updated, session_id, turn))
    return Notes(notes.revision + 1, tuple(entries))
