"""chat 的工作区文本引用、路径候选和冻结消息。"""

import os
import re
import stat
from html import escape
from pathlib import Path, PureWindowsPath

from .safety import Decision, SafetyPolicy
from .tools.output_accumulator import MAX_BYTES

_REFERENCE = re.compile(r'(?<!\S)@(?:"(?P<quoted>[^"\r\n]*)(?P<closed>"|(?=\r?$))|(?P<bare>[^\s"]*))',
                        re.MULTILINE)
_PATH_MARKER = re.compile(r"[./\\]|^[a-zA-Z]:")
_NON_TEXT = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_START = "<workspace_files>\n"
_END = "\n</workspace_files>\n\n"
_SHELL_END = "\n</shell_output>\n\n"


class FileReferenceError(ValueError):
    """引用无效，用户消息尚未保存。"""


def _checked_path(policy: SafetyPolicy, path: str) -> Path:
    # Windows 的盘符相对路径与根相对路径也不能作为工作区相对路径。
    if Path(path).anchor or PureWindowsPath(path).anchor:
        raise ValueError("请使用工作区相对路径")
    target = (Path(policy.workspace_root) / path).resolve()
    if policy.check_path(path, expected=target) is not Decision.ALLOW:
        raise ValueError("路径超出工作区")
    return target


def _read_file(policy: SafetyPolicy, path: str, target: Path, limit: int) -> str:
    if not stat.S_ISREG(target.stat().st_mode):
        raise ValueError("需要普通文本文件")
    from .tools.file_access import open_regular
    with open_regular(target) as stream:
        def current_file():
            return (_checked_path(policy, path) == target
                    and os.path.samestat(os.fstat(stream.fileno()), target.stat()))

        if not current_file():
            raise ValueError("读取前路径已变化")
        data = stream.read(limit + 1)
        if not current_file():
            raise ValueError("读取期间路径已变化")
    if len(data) > limit:
        raise ValueError(f"引用正文及标记合计上限为 {MAX_BYTES // 1024} KiB")
    content = data.decode("utf-8-sig")
    if _NON_TEXT.search(content):
        raise ValueError("文件含二进制控制字符")
    return content


def _without_shell_context(text: str) -> str:
    """``!`` 输出是命令结果，不参与 ``@`` 文件引用解析。"""
    if text.startswith("<shell_output>\n"):
        _, separator, original = text.partition(_SHELL_END)
        if separator:
            return original
    return text


def attach_workspace_files(raw: str, expanded: str, workspace: str) -> str:
    policy = SafetyPolicy(workspace)
    remaining = MAX_BYTES
    seen = set()
    blocks = []
    for match in _REFERENCE.finditer(_without_shell_context(raw)):
        path = match["quoted"]
        if path is None:
            path = match["bare"]
            if path.startswith("@") or not _PATH_MARKER.search(path):
                continue
        try:
            if match["quoted"] is not None and (not path or not match["closed"]):
                raise ValueError('请用 @"路径" 提交完整的非空路径')
            path = path.replace("\\", "/")
            target = _checked_path(policy, path)
            if target in seen:
                continue
            content = _read_file(policy, path, target, remaining)
            block = f'<file path="{escape(path)}">\n{escape(content, quote=False)}\n</file>'
            remaining -= len(block.encode("utf-8")) + 1
            if remaining < 0:
                raise ValueError(f"引用正文及标记合计上限为 {MAX_BYTES // 1024} KiB")
            seen.add(target)
            blocks.append(block)
        except FileNotFoundError as exc:
            raise FileReferenceError(f"文件引用 {path!r} 不存在；原始输入未提交。") from exc
        except UnicodeDecodeError as exc:
            raise FileReferenceError(f"文件引用 {path!r} 无法按 UTF-8 解码；原始输入未提交。") from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise FileReferenceError(f"文件引用 {path!r} 无法读取：{exc}；原始输入未提交。") from exc
    return _START + "\n".join(blocks) + _END + expanded if blocks else expanded


def without_workspace_files(content: str) -> str:
    if content.startswith(_START):
        _, separator, original = content.partition(_END)
        if separator:
            return original
    return content


def complete_workspace_files(before: str, workspace: str):
    match = next((item for item in _REFERENCE.finditer(before) if item.end() == len(before)), None)
    if match is None or match["closed"]:
        return
    quoted = match["quoted"] is not None
    prefix = match["quoted"] if quoted else match["bare"]
    if prefix.startswith("@"):
        return
    directory, slash, partial = prefix.replace("\\", "/").rpartition("/")
    policy = SafetyPolicy(workspace)
    try:
        parent = _checked_path(policy, directory + slash or ".")
        with os.scandir(parent) as entries:
            candidates = []
            for entry in entries:
                if not entry.name.casefold().startswith(partial.casefold()):
                    continue
                if '"' in entry.name or any(ord(char) < 32 for char in entry.name):
                    continue
                path = directory + slash + entry.name
                try:
                    target = _checked_path(policy, path)
                    is_dir = target.is_dir()
                    if not is_dir and not target.is_file():
                        continue
                except (OSError, RuntimeError, ValueError):
                    continue
                label = path + ("/" if is_dir else "")
                use_quotes = quoted or any(c.isspace() for c in label) or not _PATH_MARKER.search(label)
                value = ('@"' if use_quotes else "@") + label
                if not is_dir:
                    value += '" ' if use_quotes else " "
                if value.rstrip() != match[0]:
                    candidates.append((value, len(match[0]), label))
                if len(candidates) == 50:
                    break
            yield from sorted(candidates, key=lambda item: item[2].casefold())
    except (OSError, RuntimeError, ValueError):
        return
