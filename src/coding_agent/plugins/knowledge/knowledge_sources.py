"""只访问显式选择的项目相对路径。目录授权在预览时展开成有限的文件清单。"""

from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path, PureWindowsPath
import re
import stat
from time import monotonic

from coding_agent.host.session.export import known_keys, redact, safe_text
from coding_agent.host.file_access import open_regular, pinned_parent
from coding_agent.host.safety import Decision, SafetyPolicy
from .api import index_document
from .knowledge_store import KnowledgeError, MAX_CHUNKS, MAX_FILES, MAX_TOTAL


MAX_FILE = 256 * 1024
MAX_ENTRIES = 4096
MAX_SECONDS = 8
_PRIVATE = re.compile(
    r"(?:^|[-_. ])(?:credentials?|passwords?|passwd|secrets?|sessions?|api[-_ ]?keys?|tokens?|"
    r"keys?|id_rsa|id_ed25519|id_ecdsa|auth|cookies?|env|pem|p12|pfx)(?:$|[-_. ])", re.I)
_CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|passwd|api[_ -]?key|access[_ -]?token|secret|"
    r"""authorization|token|密钥|密码)["']?\s*[:=：]\s*\S|Bearer\s+\S+""", re.I)


def relative(raw):
    path = Path(raw)
    if (not raw.strip() or path.anchor or PureWindowsPath(raw).anchor or ".." in path.parts
            or any(":" in p or "\\" in p or not p.isprintable() for p in path.parts)
            or len(raw) > 400 or len(path.parts) > 32):
        raise KnowledgeError("请使用项目内的普通相对路径。")
    return path.as_posix()


def credentials(config):
    return (config.api_key, *known_keys(config), *config.export_secrets_from_env())


def sensitive(text, keys):
    return redact(text, keys) != text or bool(_CREDENTIAL.search(text))


class Skip(Exception):
    """单个来源不可用。只将固定分类计入报告。"""


@contextmanager
def _children(target):
    """枚举时同样防止路径被替换成链接，平台支持时固定目录句柄。"""
    with pinned_parent(target) as path:
        if os.scandir not in os.supports_fd:
            with os.scandir(path) as entries:
                yield entries
            return
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if path.resolve() != target or not os.path.samestat(os.fstat(fd), target.lstat()):
                raise Skip("目录变化")
            with os.scandir(fd) as entries:
                yield entries
        finally:
            os.close(fd)


class Sources:
    def __init__(self, config, store):
        self.config = config
        self.root = config._bound_workspace
        self.sessions = {store.root, Path(config.session_dir).resolve(), (self.root / config.session_dir).resolve()}
        self.policy = SafetyPolicy(str(self.root))
        self.keys = credentials(config)
        self.deadline = monotonic() + MAX_SECONDS
        self.remaining = MAX_TOTAL
        self.skips = Counter()

    def check(self):
        if monotonic() > self.deadline:
            raise KnowledgeError("知识库操作超时，请缩小范围。")
        self.config.check_workspace_binding()

    def _inspect(self, name):
        path = Path(relative(name))
        if any(p.startswith(".") or _PRIVATE.search(p) or re.search("凭据|密钥|密码|令牌|会话", p) for p in path.parts):
            raise Skip("受保护")
        if sensitive(name, self.keys):
            raise Skip("受保护")
        target = self.root / path
        if any(target.is_relative_to(root) for root in self.sessions):
            raise Skip("会话目录")
        # 逐级检查，不能先 resolve 再接受指向工作区内部的链接。
        current = self.root
        for part in path.parts:
            current /= part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or current.is_junction():
                raise Skip("链接")
        if self.policy.check_path(target, expected=target) is not Decision.ALLOW:
            raise Skip("受保护")
        info = target.lstat()
        if stat.S_ISDIR(info.st_mode):
            return target, None
        if target.suffix.casefold() not in {".md", ".txt"}:
            raise Skip("不支持的格式")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Skip("链接或特殊文件")
        if info.st_size > MAX_FILE:
            raise Skip("单文件超限")
        return target, (info.st_size, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)

    def preview(self, raw):
        """预览只读取文件元数据。超出遍历限额时整次停止，避免默默授权部分清单。"""
        pending = [relative(raw)]
        entries = 1
        result = {}
        while pending:
            self.check()
            name = pending.pop()
            try:
                target, stamp = self._inspect(name)
                if stamp is None:
                    with _children(target) as children:
                        for entry in children:
                            entries += 1
                            if entries > MAX_ENTRIES or monotonic() > self.deadline:
                                raise KnowledgeError("扫描超限，请缩小范围。")
                            child = (Path(name) / entry.name).as_posix()
                            if len(child) > 400 or len(Path(child).parts) > 32 or not child.isprintable():
                                self.skips["路径无效"] += 1
                            else:
                                pending.append(child)
                else:
                    if len(result) >= MAX_FILES or stamp[0] > self.remaining:
                        raise KnowledgeError("文件数量或总字节超限，请缩小范围。")
                    result[name] = stamp
                    self.remaining -= stamp[0]
            except Skip as exc:
                self.skips[str(exc)] += 1
            except OSError:
                self.skips["无法读取"] += 1
        return dict(sorted(result.items()))

    def _read(self, name, expected=None):
        self.check()
        target, stamp = self._inspect(name)
        if stamp is None:
            raise Skip("非普通文件")
        if expected is not None and expected != stamp:
            raise KnowledgeError("清单已变化，请重新预览。")
        if stamp[0] > self.remaining:
            raise Skip("总字节超限")
        try:
            with open_regular(target) as stream:
                raw = stream.read(stamp[0] + 1)
        except ValueError:
            raise Skip("读取时路径变化") from None
        self.remaining -= len(raw)
        if len(raw) != stamp[0] or self._inspect(name)[1] != stamp:
            raise Skip("读取时文件变化")
        if b"\x00" in raw:
            raise Skip("二进制")
        try:
            text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            raise Skip("UTF-8 解码失败") from None
        if safe_text(text) != text:
            raise Skip("二进制或控制符")
        if sensitive(text, self.keys):
            raise Skip("疑似凭据")
        return sha256(raw).hexdigest(), text, len(raw)

    def current(self, doc):
        try:
            revision, text, _ = self._read(doc.path)
        except (Skip, OSError):
            return None
        return text if revision == doc.revision else None

    def update(self, base, selection=None):
        """只处理清单内的文件。刷新时不再枚举目录，解析失败保留旧位置但不能取回旧正文。"""
        docs = base.docs.copy()
        counts = Counter()
        available = MAX_CHUNKS
        for name in (selection if selection is not None else base.docs):
            try:
                revision, text, size = self._read(name, selection[name] if selection is not None else None)
            except FileNotFoundError:
                if selection is None:
                    docs.pop(name)
                    counts["删除"] += 1
                else:
                    raise KnowledgeError("清单已变化，请重新预览。") from None
            except Skip as exc:
                self.skips[str(exc)] += 1
            except OSError:
                self.skips["无法读取"] += 1
            else:
                if name in docs and docs[name].revision == revision:
                    counts["未变"] += 1
                    continue
                counts["修改" if name in docs else "新增"] += 1
                try:
                    docs[name] = index_document(name, revision, text, size=size, max_chunks=available)
                except OverflowError:
                    raise KnowledgeError("片段过多，请缩小范围。") from None
                available -= len(docs[name].chunks)
        self.check()
        return docs, counts
