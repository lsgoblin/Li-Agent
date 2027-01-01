"""项目笔记的共享数据契约。旧列表只在内存中取得稳定 ID 和顺序。"""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re

from coding_agent.host.session.export import redact, safe_text

MAX_NOTES = 32
MAX_TEXT = 500
_CREDENTIAL = re.compile(
    r"(?i)(?:password|passwd|secret|token|api[-_ ]?key|authorization|cookie|access_key)"
    r"['\"]?\s*[:：=]|bearer\s+\S+|-----BEGIN .*PRIVATE KEY|(?:密码|密钥|令牌)\s*[:：=是]"
    r"|://[^/\s]+:[^/\s]+@|\b(?:gh[pousr]_|github_pat_|AKIA)[\w-]{8,}"
)


class NoteError(ValueError):
    """仅包含可向用户展示的错误，不附带凭据、存储路径或底层异常。"""


def checked_text(text, secrets=()):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise NoteError("记忆文本应为 1 至 500 字。")
    if safe_text(text) != text or redact(text, secrets) != text or _CREDENTIAL.search(text):
        raise NoteError("记忆含疑似凭据或不可显示字符，已停止处理。")
    return text.strip()


@dataclass(frozen=True)
class Note:
    id: str
    text: str
    updated_at: int
    session_id: str | None = None
    turn: int | None = None


@dataclass(frozen=True)
class Notes:
    revision: int
    entries: tuple[Note, ...]

    def encode(self):
        return {"schema_version": 1, "revision": self.revision, "entries": [asdict(n) for n in self.entries]}

    @property
    def version(self):
        # 老文件没有 revision，且可能仍被旧版程序修改。
        return self.revision, sha256(json.dumps(self.encode(), sort_keys=True).encode()).digest()

    def matching(self, query=""):
        key = query.strip().casefold()
        return sorted((n for n in self.entries if key in n.text.casefold()),
                      key=lambda n: (n.text.casefold() == key, n.updated_at), reverse=True)


def decode(value, secrets=()):
    invalid = "项目记忆格式或版本无效，原记录已保留。"
    legacy = isinstance(value, list)
    if legacy:
        rows, revision = value, 0
    elif (isinstance(value, dict) and set(value) == {"schema_version", "revision", "entries"}
          and type(value["schema_version"]) is int and value["schema_version"] == 1
          and type(value["revision"]) is int and value["revision"] > 0 and isinstance(value["entries"], list)):
        rows, revision = value["entries"], value["revision"]
    else:
        raise NoteError(invalid)
    if len(rows) > MAX_NOTES:
        raise NoteError("项目记忆超过 32 条，原记录已保留。")
    notes = []
    for index, row in enumerate(rows):
        if legacy:
            text = checked_text(row, secrets)
            identity = sha256(f"{index}:{text}".encode()).hexdigest()[:16]
            note = Note(identity, text, index + 1)
        else:
            if not isinstance(row, dict):
                raise NoteError(invalid)
            try:
                note = Note(**row)
            except TypeError:
                raise NoteError(invalid) from None
            if (not isinstance(note.id, str) or not re.fullmatch("[a-f0-9]{16}", note.id)
                    or type(note.updated_at) is not int or not 0 < note.updated_at < 2**63
                    or note.session_id is not None and (not isinstance(note.session_id, str)
                                                        or not re.fullmatch("[a-f0-9]{32}", note.session_id))
                    or note.turn is not None and (type(note.turn) is not int or note.turn < 1)
                    or checked_text(note.text, secrets) != note.text):
                raise NoteError(invalid)
        if any(n.id == note.id or n.text == note.text for n in notes):
            raise NoteError(invalid)
        notes.append(note)
    return Notes(revision, tuple(notes))
