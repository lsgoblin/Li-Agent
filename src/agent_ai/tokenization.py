"""DeepSeek-V4.1-Flash 的可选离线文本计量。只加载固定版本的数据文件。"""

from collections import OrderedDict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

FLASH = "DeepSeek-V4.1-Flash"
_TOKENIZER = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
_TEMPLATE = "d959d804d5101b79a49b6ff1bf3c54cd5affa9a5a78c503d925f3090040b31c3"
# 固定词表中三个角色标记均为独立 added token，不会跨边界合并。
_ROLE = re.compile(r"<｜(?:System|Assistant|User)｜>")
_LINE = re.compile(r"\n(?=[a-zA-Z0-9一-龥])")


def _parts(prompt: str):
    # 固定预分词规则不会把换行与紧随其后的字母、数字或汉字合并。
    # 大段多行正文在这些边界切块，单行长串仍整段处理。
    start = 0
    for marker in _ROLE.finditer(prompt):
        yield from _lines(prompt, start, marker.start())
        start = marker.start()
    yield from _lines(prompt, start, len(prompt))


def _lines(prompt, start, end):
    while end - start > 32768:
        boundary = _LINE.search(prompt, start + 32767, end)
        if not boundary:
            break
        yield prompt[start:boundary.end()]
        start = boundary.end()
    if end > start:
        yield prompt[start:end]


def _verified(path: Path, digest: str) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(8 * 1024 * 1024)
    if sha256(data).hexdigest() != digest:
        raise ValueError("分词文件校验失败")
    return data


@lru_cache(maxsize=1)
def _assets(directory: Path):
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    from tokenizers import Tokenizer

    template = _verified(directory / "chat_template.jinja", _TEMPLATE)
    vocab = _verified(directory / "tokenizer.json", _TOKENIZER)
    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True,
                                       extensions=["jinja2.ext.loopcontrols"])
    env.filters["tojson"] = lambda obj: json.dumps(obj, ensure_ascii=False)
    return env.from_string(template.decode()), Tokenizer.from_buffer(vocab)


def _message(message):
    if message.get("images") or not isinstance(message.get("content") or "", str):
        raise ValueError("仅支持文本")
    if not message.get("tool_calls"):
        return message
    calls = []
    for call in message["tool_calls"]:
        fn = call["function"]
        args = fn["arguments"]
        if isinstance(args, str):
            args = json.loads(args)
        if not isinstance(args, dict):
            raise ValueError("工具参数须为对象")
        calls.append({**call, "function": {**fn, "arguments": args}})
    return {**message, "tool_calls": calls}


class FlashCounter:
    """一次执行共享片段长度。缓存键来自最终模板文本，不保留原文。"""

    def __init__(self, directory: Path, effort: str | None):
        self.directory = directory
        self.effort = effort
        self._counts: OrderedDict[bytes, int] = OrderedDict()
        self._disabled = False

    def count(self, messages, tools) -> int | None:
        if self._disabled or self.effort not in (None, "low", "medium", "high", "max"):
            return None
        try:
            template, tokenizer = _assets(self.directory)
        except Exception:
            # 可选依赖加载失败或资产版本不匹配，本次执行不再重试。
            self._disabled = True
            return None
        try:
            prompt = template.render(messages=[_message(m) for m in messages], tools=tools or None,
                                     reasoning_effort=self.effort, add_generation_prompt=True)
            return sum(self._size(tokenizer, part) for part in _parts(prompt))
        except Exception:
            # 模板、工具参数或分词库拒绝该视图时，整次请求改用本地估算。
            return None

    def _size(self, tokenizer, part: str) -> int:
        key = sha256(part.encode()).digest()
        if key in self._counts:
            self._counts.move_to_end(key)
            return self._counts[key]
        size = len(tokenizer.encode_batch_fast([part], add_special_tokens=False)[0])
        self._counts[key] = size
        if len(self._counts) > 4096:
            self._counts.popitem(last=False)
        return size
