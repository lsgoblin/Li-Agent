"""按声明顺序核对证据和派发名额，不依赖会话存储或其他功能包。"""

from dataclasses import dataclass
import re


def validate_items(items):
    if not isinstance(items, list) or not items:
        raise ValueError("请提供非空的任务数组。")
    seen = set()
    for index, item in enumerate(items, 1):
        if (not isinstance(item, dict) or item.keys() - {"model"} != {"item_id", "task", "role"}
                or not isinstance(item["item_id"], str)
                or not re.fullmatch(r"[\w-]{1,64}", item["item_id"])):
            raise ValueError(f"第 {index} 项需要 item_id、task、role，可选 model。")
        name = item["item_id"]
        if name in seen:
            raise ValueError(f"成员 {name} 重复。")
        seen.add(name)
        if (not isinstance(item["task"], str) or not item["task"].strip()
                or not isinstance(item["role"], str) or not re.fullmatch("[a-z][a-z0-9_-]{0,63}", item["role"])
                or "model" in item and (not isinstance(item["model"], str) or not item["model"]
                                       or not item["model"].isprintable() or any(c.isspace() for c in item["model"]))):
            raise ValueError(f"成员 {name} 的任务、角色或模型无效。")


@dataclass(frozen=True)
class Member:
    group_id: str
    item_id: str
    child_session_id: str
    call_id: str
    step: int
    turn: int = 1


@dataclass(frozen=True)
class Result:
    member: Member
    status: str
    evidence: str


@dataclass(frozen=True)
class Decision:
    status: str
    start: tuple[Member, ...]
    stop: tuple[Member, ...]
    results: tuple[Result, ...]


def reconcile(members, results=(), *, active=(), limit=2, cancel=(), cancel_all=False):
    """limit 为总名额。stop 包括尚未派发的取消项，须由宿主确认后才能收尾。"""
    members = tuple(members)
    if (not members or type(limit) is not int or limit < 0
            or len({(m.group_id, m.step) for m in members}) != 1
            or any(type(m.step) is not int or m.step < 1 or type(m.turn) is not int or m.turn != 1
                   or any(not isinstance(value, str) or not value.strip()
                          for value in (m.group_id, m.item_id, m.child_session_id, m.call_id)) for m in members)
            or any(len({getattr(m, key) for m in members}) != len(members)
                   for key in ("item_id", "call_id", "child_session_id"))):
        raise ValueError("组成员绑定或并发名额无效。")
    expected = set(members)
    active, cancel = set(active), set(cancel)
    if not (active | cancel) <= expected:
        raise ValueError("指定的成员不属于本组。")
    saved = {}
    blocked = False
    for result in results:
        member = result.member
        if (member not in expected or type(member.step) is not int or type(member.turn) is not int
                or result.status not in ("done", "failed", "timed_out", "cancelled")
                or not isinstance(result.evidence, str)
                or not re.fullmatch(re.escape(member.child_session_id) + r"#[1-9][0-9]*", result.evidence)
                or member in saved and saved[member] != result):
            blocked = True
        else:
            saved[member] = result
    ordered = tuple(saved[m] for m in members if m in saved)
    remaining = [m for m in members if m not in saved]
    if blocked:
        return Decision("blocked", (), tuple(remaining), ordered)
    stop = tuple(m for m in remaining if cancel_all or m in cancel)
    if remaining:
        free = max(0, limit - len(active - saved.keys()))
        ready = tuple(m for m in remaining if m not in active and m not in stop)
        return Decision("running", ready[:free], stop, ordered)
    states = {r.status for r in ordered}
    if cancel_all or states == {"cancelled"}:
        status = "cancelled"
    elif states == {"done"}:
        status = "succeeded"
    elif "done" in states:
        status = "partial"
    else:
        status = "failed"
    return Decision(status, (), (), ordered)
