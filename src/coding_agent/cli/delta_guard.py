"""跨片展示过滤，运行事件与原始会话保持不变。"""

from collections import deque
from dataclasses import replace
import re

from coding_agent.host.session.export import _variants


class DeltaGuard:
    """按消息和输出通道保留疑似凭据前缀，沿用原事件编号。"""

    def __init__(self, secrets):
        self.variants = tuple(_variants(secrets))
        self._known = re.compile("|".join(map(re.escape, self.variants))) if self.variants else None
        self.reset()

    def reset(self):
        self._message = None
        self._pending = {}
        self._in_key = set()
        self._queue = deque()
        self._queued_chars = 0
        self._blocked = False

    def _suffix(self, text):
        # 只检查可能跨片的后缀，普通文字立即显示。
        cut = len(text)
        for key in (*self.variants, "sk-"):
            start = max(0, len(text) - len(key) + 1)
            pos = text.find(key[0], start, cut)
            while pos >= 0:
                if key.startswith(text[pos:]):
                    cut = pos
                    break
                pos = text.find(key[0], pos + 1, cut)
        return cut

    def _finish(self, complete):
        for channel, (pending, suffix) in self._pending.items():
            if channel in self._in_key:
                suffix = re.sub(r"^[A-Za-z0-9_-]+", "", suffix)
            if self._known:
                suffix = self._known.sub("[REDACTED]", suffix)
            suffix = re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", suffix)
            pending.data["text"] += suffix if complete else "[REDACTED]"
        queue = self._queue
        self.reset()
        return queue

    def feed(self, event):
        if event.kind not in {"text_delta", "reasoning_delta"}:
            yield from self._finish(event.kind == "message_end")
            yield event
            return
        channel = event.kind
        message = event.run_id, event.step, event.data.get("message_index")
        if message != self._message:
            yield from self._finish(False)
            self._message = message
        if self._blocked:
            yield replace(event, data={**event.data, "text": ""})
            return
        _, prefix = self._pending.pop(channel, (None, ""))
        text = prefix + event.data["text"]
        # 先匹配已知的完整值，再处理未知长度的 sk- 值。
        cut = self._suffix(text)
        if self._known:
            # 带补位的 Base64 与省略补位的形式可能有公共前缀。
            for match in self._known.finditer(text):
                if match.start() >= cut:
                    break
                cut = max(cut, match.end())
        tail = text[cut:]
        text = self._known.sub("[REDACTED]", text[:cut]) if self._known else text[:cut]
        if channel in self._in_key:
            text = re.sub(r"^[A-Za-z0-9_-]+", "", text)
            if text:
                self._in_key.remove(channel)
        if re.search(r"sk-[A-Za-z0-9_-]*\Z", text):
            self._in_key.add(channel)
        text = re.sub(r"sk-[A-Za-z0-9_-]*", "[REDACTED]", text)
        safe = replace(event, data={**event.data, "text": text})
        if tail:
            self._pending[channel] = safe, tail
        self._queue.append(safe)
        self._queued_chars += len(text)
        while self._queue and not any(self._queue[0] is item for item, _ in self._pending.values()):
            head = self._queue.popleft()
            self._queued_chars -= len(head.data["text"])
            yield head
        # 交替通道可能让首个未决分片一直等待。超过缓存上限时停止展示该消息的后续分片。
        if len(self._queue) > 128 or self._queued_chars > 256_000:
            yield from self._finish(False)
            self._message = message
            self._blocked = True
