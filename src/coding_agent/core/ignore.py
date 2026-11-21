"""技能发现使用的 gitignore 风格规则子集，不执行外部命令。

只实现技能目录扫描需要的语义：逐目录读取 .gitignore/.ignore/.fdignore，
规则相对所在目录、后规则覆盖前规则、支持 ! 反向与目录尾斜杠。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

IGNORE_FILE_NAMES = (".gitignore", ".ignore", ".fdignore")
MAX_IGNORE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class IgnoreRule:
    base: Path
    regex: re.Pattern[str]
    negated: bool
    directory_only: bool


@dataclass(frozen=True)
class IgnoreMatcher:
    rules: tuple[IgnoreRule, ...] = ()

    def extend(self, directory: Path) -> tuple["IgnoreMatcher", list[tuple[Path, str]]]:
        rules, warnings = load_ignore_rules(directory)
        return IgnoreMatcher(self.rules + tuple(rules)), warnings

    def ignores(self, path: Path, *, is_dir: bool) -> bool:
        # 后加入的规则（更深目录、更晚文件）优先。
        for rule in reversed(self.rules):
            if rule.directory_only and not is_dir:
                continue
            try:
                relative = path.relative_to(rule.base).as_posix()
            except ValueError:
                continue
            if relative == ".":
                continue
            if rule.regex.match(relative):
                return not rule.negated
        return False


def _strip_trailing_spaces(line: str) -> str:
    end = len(line)
    while end and line[end - 1] == " ":
        backslashes = 0
        index = end - 2
        while index >= 0 and line[index] == "\\":
            backslashes += 1
            index -= 1
        if backslashes % 2:
            break
        end -= 1
    return line[:end]


def _class_end(pattern: str, start: int) -> int | None:
    index = start + 1
    if index < len(pattern) and pattern[index] in "!^":
        index += 1
    if index < len(pattern) and pattern[index] == "]":
        index += 1
    while index < len(pattern):
        if pattern[index] == "\\":
            index += 2
            continue
        if pattern[index] == "]":
            return index
        index += 1
    return None


def _glob_to_regex(pattern: str) -> str:
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            if index + 1 < len(pattern):
                parts.append(re.escape(pattern[index + 1]))
                index += 2
            else:
                parts.append(re.escape("\\"))
                index += 1
        elif char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                if index + 2 < len(pattern) and pattern[index + 2] == "/":
                    parts.append("(?:[^/]+/)*")
                    index += 3
                else:
                    parts.append(".*")
                    index += 2
            else:
                parts.append("[^/]*")
                index += 1
        elif char == "?":
            parts.append("[^/]")
            index += 1
        elif char == "[":
            end = _class_end(pattern, index)
            if end is None:
                parts.append(r"\[")
                index += 1
            else:
                content = pattern[index + 1:end]
                if content.startswith("!"):
                    content = "^" + content[1:]
                elif content.startswith("^"):
                    content = "\\" + content
                content = content.replace("\\", "\\\\")
                parts.append("[" + content + "]")
                index = end + 1
        else:
            parts.append(re.escape(char))
            index += 1
    return "".join(parts)


def _parse_line(line: str) -> tuple[str, bool, bool, bool] | None:
    """返回 (pattern, negated, directory_only, anchored)。"""
    line = _strip_trailing_spaces(line.rstrip("\r\n"))
    if not line:
        return None
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.startswith("#") and not stripped.startswith("\\#"):
        return None
    negated = False
    if line.startswith("!"):
        negated = True
        line = line[1:]
    elif line.startswith("\\!"):
        line = line[1:]
    directory_only = line.endswith("/")
    if directory_only:
        line = line.rstrip("/")
    anchored = line.startswith("/") or "/" in line
    if line.startswith("/"):
        line = line[1:]
    if not line:
        return None
    return line, negated, directory_only, anchored


def _compile(pattern: str, anchored: bool) -> re.Pattern[str]:
    body = _glob_to_regex(pattern)
    prefix = "^" if anchored else "^(?:.*/)?"
    return re.compile(prefix + body + "$")


def load_ignore_rules(directory: Path) -> tuple[list[IgnoreRule], list[tuple[Path, str]]]:
    rules: list[IgnoreRule] = []
    warnings: list[tuple[Path, str]] = []
    for name in IGNORE_FILE_NAMES:
        path = directory / name
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_IGNORE_BYTES + 1)
        except FileNotFoundError:
            continue
        except OSError as exc:
            warnings.append((path, f"忽略规则读取失败：{exc}"))
            continue
        if len(data) > MAX_IGNORE_BYTES:
            warnings.append((path, f"忽略规则超过 {MAX_IGNORE_BYTES} 字节，已跳过"))
            continue
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            warnings.append((path, f"忽略规则必须是 UTF-8 文本：{exc}"))
            continue
        for line in text.splitlines():
            parsed = _parse_line(line)
            if parsed is None:
                continue
            pattern, negated, directory_only, anchored = parsed
            rules.append(IgnoreRule(directory, _compile(pattern, anchored), negated, directory_only))
    return rules, warnings
