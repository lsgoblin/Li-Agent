"""只索引位置和词项摘要。查询时由宿主复核当前原文。"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256
import re


FORMAT = 1
CHUNK_CHARS = 600
_HAN = r"\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002fa1f"
_WORD = re.compile(rf"[{_HAN}]+|[^\W{_HAN}]+")
_HEADING = re.compile(r"^ {0,3}#{1,6}\s+")


def _terms(text):
    # 派生数据也按敏感数据处理。索引不保留一整行标识符或标题原文。
    words = set()
    for match in _WORD.finditer(text.casefold()):
        word = match[0]
        if re.match(rf"[{_HAN}]", word):
            words.update(word[i:i + 2] for i in range(len(word) - 1))
        else:
            words.add(word)
    return frozenset(sha256(word.encode()).hexdigest()[:32] for word in words)


@dataclass(frozen=True)
class Chunk:
    first: int
    last: int
    begin: int
    end: int
    terms: frozenset[str]
    title: frozenset[str]


@dataclass(frozen=True)
class Document:
    path: str
    revision: str
    chunks: tuple[Chunk, ...]
    size: int

    @property
    def source_id(self):
        return sha256(self.path.encode()).hexdigest()


@dataclass(frozen=True)
class Hit:
    id: str
    path: str
    source_id: str
    revision: str
    first: int
    last: int
    text: str

    @property
    def location(self):
        return f"{self.path}:{self.first}-{self.last}"


def index_document(path: str, revision: str, text: str, *, size: int | None = None,
                   max_chunks: int = 8192) -> Document:
    """text 使用 LF。按段落分块，整行放不下时才切行内字符。"""
    chunks = []
    begin = end = first = last = offset = 0
    title = frozenset()

    def flush():
        if end > begin:
            if len(chunks) >= max_chunks:
                raise OverflowError("片段数超限")
            terms = _terms(text[begin:end])
            chunks.append(Chunk(first, last, begin, end, terms, title & terms))

    for number, line in enumerate(text.split("\n"), 1):
        heading = _HEADING.match(line)
        if heading or not line.strip() or offset + len(line) - begin > CHUNK_CHARS:
            flush()
            begin = end = offset
        if heading:
            title = _terms(line[:CHUNK_CHARS])
        if line.strip():
            pos = offset
            while pos < offset + len(line):
                if pos != offset:
                    flush()
                    begin = end = pos
                if end == begin:
                    first, begin = number, pos
                last, end = number, min(pos + CHUNK_CHARS, offset + len(line))
                # 保留跨窗口的中文双字词。长行的最后一个窗口单独结束。
                pos = end - 1 if end < offset + len(line) else end
            if len(line) > CHUNK_CHARS:
                flush()
                begin = end
        offset += len(line) + 1
    flush()
    return Document(path, revision, tuple(chunks), len(text.encode()) if size is None else size)


def search(sources: Iterable[Document], query: str, *, read: Callable[[Document], str | None],
           limit: int = 5, budget: int = 2400, discarded: Counter | None = None) -> list[Hit]:
    """read 仅返回仍授权、版本匹配的文本。budget 以正文字符计，完整请求另行估算。"""
    if not query.strip() or len(query) > 512 or limit < 0 or budget < 0:
        raise ValueError("请检查查询长度和检索预算。")
    skipped = discarded if discarded is not None else Counter()
    query = query.strip()
    terms = _terms(query)
    single = re.fullmatch(rf"[{_HAN}]", query)
    ranked = []
    for doc in sources:
        text = read(doc)
        if text is None:
            skipped["来源失效，请刷新或重选"] += 1
            continue
        for chunk in doc.chunks:
            score = len(terms & chunk.terms)
            if single:
                score = int(query in text[chunk.begin:chunk.end])
            if score:
                key = (-score, -len(terms & chunk.title), doc.path, chunk.first, chunk.begin)
                if ranked:
                    old_key, old_doc, old, _ = ranked[-1]
                    if (old_doc == doc and chunk.first <= old.last and chunk.begin <= old.end
                            and chunk.end - old.begin <= min(budget, 2 * CHUNK_CHARS)):
                        ranked.pop()
                        key = min(key, old_key)
                        chunk = Chunk(old.first, chunk.last, old.begin, chunk.end,
                                      old.terms | chunk.terms, old.title | chunk.title)
                        skipped["重叠行"] += 1
                ranked.append((key, doc, chunk, text))

    hits = []
    for _, doc, chunk, text in sorted(ranked, key=lambda item: item[0]):
        excerpt = text[chunk.begin:chunk.end]
        # 长行切成多个窗口时，保留排名最高的窗口，避免同一行反复计入引用。
        if any(h.path == doc.path and h.first <= chunk.last and chunk.first <= h.last for h in hits):
            skipped["重叠行"] += 1
        elif len(hits) >= limit:
            skipped["条数上限"] += 1
        elif len(excerpt) > budget:
            skipped["片段预算不足"] += 1
        else:
            budget -= len(excerpt)
            hits.append(Hit(f"K{len(hits) + 1}", doc.path, doc.source_id, doc.revision,
                            chunk.first, chunk.last, excerpt))
    return hits
