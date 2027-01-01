"""从已完成的工具组增量重建验证记录。仅向下一次发送视图提供建议。"""

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from coding_agent.host.session.diagnostics import check_kind


def delivery_hint(used: int, limit: int | None, messages: list, *, include_tool_hints: bool = True) -> str | None:
    """按本轮累计步数提醒，恢复后沿用原预算。"""
    remaining = None if limit is None else limit - used
    if remaining in (1, 3):
        return (f"本轮还可请求模型 {remaining} 次（含本次）。"
                + ("请根据已有证据答复，说明未完成项。" if remaining == 1 else
                   "优先完成必要交付和检查，留出最后一次答复。"))
    if used and used % 16 == 0:
        return (f"本轮已用 {used} 步。对照用户要求核对实际交付物和验证证据。"
                "优先补齐缺项。若近期尝试没有新信息，请换方法或说明阻塞；已满足要求就交付。")
    if not include_tool_hints:
        return None
    # 仅检查刚完成的一批工具。写入成功本身不能证明交付物满足要求。
    writes = set()
    for message in reversed(messages):
        if message.get("role") != "tool":
            if writes and any(call["id"] in writes and call["function"]["name"] in ("edit", "write")
                              for call in message.get("tool_calls") or ()):
                return "交付前请按用户要求逐项检查最终文件，复验最近改动和边界条件，明确列出未验证项。"
            break
        if str(message.get("content")).startswith(("已修改：", "已创建 ", "已覆盖 ")):
            writes.add(message.get("tool_call_id"))
    # 错误各不相同时也提示复盘。消息前缀仅用于建议，不作为停止或审批依据。
    if len(messages) >= 6 and all(
        head.get("role") == "assistant" and len(head.get("tool_calls") or ()) == 1
        and result.get("role") == "tool" and not result.get("approval_required")
        and str(result.get("content")).startswith("工具执行失败：")
        for head, result in zip(messages[-6::2], messages[-5::2])
    ):
        return "近期连续三轮工具返回失败。请比较错误，先验证关键假设，避免只换参数重试。"
    return None


def _digest(value):
    return sha256(value.encode("utf-8", "surrogatepass")).digest()


@dataclass
class Evidence:
    digest: bytes
    label: str
    failed: bool
    count: int = 1
    reminded: bool = False


def _object(raw):
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


_SOURCES = {"browser": "浏览器", "internal": "内部", "synthetic": "合成事件", "manual": "人工"}
_ITEMS = {"pause": "暂停解锁", "remove": "左键移除", "place": "右键放置",
          "browser-suite": "浏览器验收套件", "screenshot": "截图", "help": "帮助"}
_BASH = re.compile(r"(?:工具执行失败：)?exit_code=(-?\d{1,10})\n(.*?)\n耗时：[\d.]+s\Z", re.S)


class Convergence:
    def __init__(self):
        self.cursor = 0
        self.records = {}
        self.pending = {}
        self.last_change = None

    def _change(self):
        self.last_change = self.cursor
        self.pending.update((k, r.label) for k, r in self.records.items() if r.failed)
        while len(self.pending) > 64:
            self.pending.pop(next(iter(self.pending)))
        self.records.clear()

    def _observe(self, key, label, value, failed):
        digest = _digest(value)
        prior = self.records.get(key)
        if prior and prior.digest == digest:
            prior.count += 1
            return
        # 新范围、结果或条件打断重复计数，已提醒的相同结论不重复提示。
        for record in self.records.values():
            record.count = 0
        if len(self.records) >= 64 and key not in self.records:
            oldest = next(iter(self.records))
            previous = self.records.pop(oldest)
            if previous.failed:
                self.pending[oldest] = previous.label
                if len(self.pending) > 64:
                    self.pending.pop(next(iter(self.pending)))
        self.records[key] = Evidence(digest, label, failed)
        if not failed:
            self.pending.pop(key, None)

    def _tool(self, fn, content):
        raw = fn.get("arguments", "")
        args = _object(raw)
        name = fn.get("name")
        if name == "read" and not content.startswith("工具执行失败："):
            scope = [args.get("path"), args.get("offset", 1), args.get("limit", 400)]
            self._observe(("read", _digest(json.dumps(scope))), "同范围文件读取", content, False)
            return
        if name in ("edit", "write") and content.startswith(("已修改：", "已创建 ", "已覆盖 ")):
            # 仅约定的临时验收目录豁免，普通测试文件也可能是交付物。
            path = args.get("path")
            if isinstance(path, str) and re.fullmatch(r"\.li-checks/[\w.-]+\.(?:m?js|cjs|py)", path):
                return
            self._change()
            return
        match = _BASH.fullmatch(content) if name == "bash" else None
        if match:
            code, output = match.groups()
            marker = output.rstrip().rsplit("\n", 1)[-1]
            if marker.startswith("LI_CHECK ") and len(marker) <= 2048:
                data = _object(marker[9:])
                source, item, result = (data.get(k) for k in ("source", "item", "result"))
                if (isinstance(source, str) and source in _SOURCES and isinstance(item, str)
                        and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", item)
                        and result in ("pass", "fail") and (code == "0" or result == "fail")):
                    label = _SOURCES[source] + _ITEMS.get(item, "检查")
                    # 不将不可信输出拼入提示。版本、条件和证据摘要变化均视作新信息。
                    value = json.dumps(data, sort_keys=True)
                    condition = _digest(json.dumps(data.get("condition"), sort_keys=True))
                    self._observe((source, item, condition), label, code + value, result == "fail")
                    return
            kind = check_kind(raw)
            if kind and "命令已中止" not in output and "命令执行超时" not in output:
                self._observe(("check", _digest(raw)), kind, code + "\n" + output, code != "0")
                return
        # 无法判断副作用或结果不完整时，丢弃旧的重复计数。
        self._change()

    def update(self, messages):
        calls = {}
        for message in messages[self.cursor:]:
            self.cursor += 1
            role = message.get("role")
            if role == "user":
                self.records.clear()
                self.pending.clear()
                self.last_change = None
            elif role == "assistant":
                # 恢复时消费历史请求已越过的提示边界。
                self._hint()
                calls = {c["id"]: c["function"] for c in message.get("tool_calls", [])}
            elif role == "tool":
                fn = calls.pop(message.get("tool_call_id"), None)
                content = message.get("content")
                if fn and not message.get("approval_required") and isinstance(content, str):
                    self._tool(fn, content)
        if calls:
            return None
        return self._hint()

    def _hint(self):
        repeated = [r for r in self.records.values() if r.count >= 3 and not r.reminded]
        if not repeated:
            return None
        for record in self.records.values():
            record.reminded = True
        gaps = set(self.pending.values()) | {r.label for r in self.records.values() if r.failed}
        advice = ("仍需核对：" + "、".join(sorted(gaps)[:3]) + "。请针对缺口修复或复验，受阻时说明限制。"
                  if gaps else "请核对用户要求，只补测尚无证据的项目。若已满足要求，请归纳证据并交付。")
        return f"运行提示：{repeated[0].label}已至少三次得到相同结果。{advice}"
