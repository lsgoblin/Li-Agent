"""知识库派生数据。每个工作区一个 SQLite 文件，临时 Chat 只用内存。"""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from coding_agent.host.disk import exclusive_file_lock
from coding_agent.host.file_access import open_regular
from .api import FORMAT, Chunk, Document


MAX_FILES = 128
MAX_TOTAL = 2 * 1024 * 1024
MAX_CHUNKS = 8192
MAX_INDEX = 32 * 1024 * 1024


class KnowledgeError(ValueError):
    """只允许固定的、可直接显示的错误。"""


@dataclass(frozen=True)
class Catalog:
    version: str = ""
    docs: dict[str, Document] = field(default_factory=dict)


def _encode(doc):
    return json.dumps([[c.first, c.last, c.begin, c.end, sorted(c.terms), sorted(c.title)]
                       for c in doc.chunks], separators=(",", ":"))


def _manifest(project, version, rows):
    digest = sha256(f"{project}/{FORMAT}/{version}".encode())
    for row in rows:
        digest.update(json.dumps(row, ensure_ascii=False).encode())
    return digest.hexdigest()


def _load(db, project):
    (owner, format_version, version, expected), = db.execute("SELECT project, format, version, digest FROM catalog")
    if owner != project or format_version != FORMAT:
        raise ValueError
    rows = db.execute("SELECT path, revision, chunks, size FROM sources ORDER BY path").fetchall()
    if not version or len(rows) > MAX_FILES or _manifest(project, version, rows) != expected:
        raise ValueError
    docs = {}
    for path, revision, data, size in rows:
        chunks = tuple(Chunk(a, b, i, j, frozenset(terms), frozenset(title))
                       for a, b, i, j, terms, title in json.loads(data))
        docs[path] = Document(path, revision, chunks, size)
    return Catalog(version, docs)


class KnowledgeStore:
    def __init__(self, config, temporary: bool, state: dict):
        self.project = sha256(repr((str(config._bound_root), str(config._bound_workspace),
                                    config._workspace_identity)).encode()).hexdigest()
        self.memory = state if temporary else None
        self.path = Path.home().resolve() / ".coding-agent" / "knowledge" / (self.project + ".sqlite3")
        self.lock = self.path.with_suffix(".lock")
        if not temporary and self.path.is_relative_to(config._bound_workspace):
            raise KnowledgeError("知识库目录不能位于工作区内。")

    def _check_path(self):
        path = self.path
        if path.parent.resolve() != path.parent:
            raise KnowledgeError("知识库目录不允许重定向。")
        for file in (path, self.lock, *(Path(str(path) + ext) for ext in ("-journal", "-wal", "-shm"))):
            try:
                info = file.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or file.resolve() != file:
                raise KnowledgeError("知识库路径不安全。")

    @contextmanager
    def _locked(self):
        self._check_path()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with exclusive_file_lock(self.lock, "知识库忙，请重试。"):
            self._check_path()
            yield

    def _empty_version(self):
        # 锁的首字节由系统使用。清库后仅留下随机版本，拒绝旧的首次建库预览。
        try:
            with open_regular(self.lock) as stream:
                stream.seek(1)
                return stream.read(16).hex()
        except FileNotFoundError:
            return ""

    def stamp(self):
        """整库移除也须确认当前版本。损坏的库不需要打开即可移除。"""
        if self.memory is not None:
            return self.load().version if ("catalog", self.project) in self.memory else None
        self._check_path()
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def load(self):
        if self.memory is not None:
            return self.memory.get(("catalog", self.project), Catalog(self.memory.get(("cleared", self.project), "")))
        if not self.stamp():
            return Catalog(self._empty_version())
        with self._locked():
            try:
                if self.path.stat().st_size > MAX_INDEX:
                    raise ValueError
                with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
                    db.execute("PRAGMA trusted_schema=OFF")
                    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_INDEX)
                    return _load(db, self.project)
            except (sqlite3.Error, ValueError, TypeError, RecursionError):
                raise KnowledgeError("知识库损坏或版本不兼容，请用 /knowledge clear 清除后重新预览建库。") from None

    def publish(self, base, docs, check):
        if len(docs) > MAX_FILES or sum(len(d.chunks) for d in docs.values()) > MAX_CHUNKS:
            raise KnowledgeError("来源或片段过多，请缩小范围。")
        if sum(d.size for d in docs.values()) > MAX_TOTAL:
            raise KnowledgeError("知识库来源总字节超限，请缩小范围。")
        version = uuid4().hex
        stale = KnowledgeError("知识库版本已变化，请重新操作。")
        if self.memory is not None:
            if self.load().version != base.version:
                raise stale
            check()
            self.memory["catalog", self.project] = Catalog(version, docs)
            return
        changed = [(p, d.revision, _encode(d), d.size) for p, d in docs.items() if d != base.docs.get(p)]
        with self._locked():
            fresh = not self.path.exists()
            if fresh and self._empty_version() != base.version:
                raise stale
            if fresh:
                self.path.touch(mode=0o600, exist_ok=False)
            try:
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("PRAGMA trusted_schema=OFF")
                    db.execute("PRAGMA secure_delete=ON")
                    db.execute("BEGIN IMMEDIATE")
                    if fresh:
                        db.execute("CREATE TABLE catalog(project TEXT, format INTEGER, version TEXT, digest TEXT)")
                        db.execute("CREATE TABLE sources(path TEXT PRIMARY KEY, revision TEXT, chunks TEXT, size INTEGER)")
                    elif _load(db, self.project).version != base.version:
                        raise stale
                    db.executemany("DELETE FROM sources WHERE path=?", [(p,) for p in base.docs.keys() - docs.keys()])
                    db.executemany("INSERT OR REPLACE INTO sources VALUES(?,?,?,?)", changed)
                    rows = db.execute("SELECT path, revision, chunks, size FROM sources ORDER BY path")
                    digest = _manifest(self.project, version, rows)
                    db.execute("DELETE FROM catalog")
                    db.execute("INSERT INTO catalog VALUES(?,?,?,?)", (self.project, FORMAT, version, digest))
                    pages, = db.execute("PRAGMA page_count").fetchone()
                    size, = db.execute("PRAGMA page_size").fetchone()
                    if pages * size > MAX_INDEX:
                        raise KnowledgeError("索引超限，请缩小范围。")
                    check()
            except BaseException:
                if fresh:
                    self.path.unlink(missing_ok=True)
                raise

    def clear(self, expected, check):
        def verify():
            if not expected or self.stamp() != expected:
                raise KnowledgeError("知识库版本已变化，请重新确认。")
            check()

        if self.memory is not None:
            verify()
            self.memory.pop(("catalog", self.project))
            self.memory["cleared", self.project] = uuid4().hex
            return
        with self._locked():
            verify()
            with self.lock.open("r+b") as lock:
                lock.seek(1)
                lock.write(uuid4().bytes)
                lock.flush()
                os.fsync(lock.fileno())
            self.path.unlink()
            for ext in ("-journal", "-wal", "-shm"):
                Path(str(self.path) + ext).unlink(missing_ok=True)
