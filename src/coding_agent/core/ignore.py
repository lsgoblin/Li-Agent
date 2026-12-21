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


# 先识别转义和完整字符类，残缺的 [ 由最后一项按字面量处理。
# 字符类开头的 !、^、] 一旦被消耗，就不能回退为结束符。
_GLOB_TOKEN = re.compile(r"""
    \\.                              # 转义字符
    | \[ [!^]?+ \]?+ (?: \\. | [^\\\]] )*+ \]
    | \*\*/ | \*\*
    | .
""", re.VERBOSE | re.DOTALL)
_WILDCARDS = {"**/": "(?:[^/]+/)*", "**": ".*", "*": "[^/]*", "?": "[^/]"}


def _glob_to_regex(pattern: str) -> str:
    parts = []
    for match in _GLOB_TOKEN.finditer(pattern):
        token = match.group()
        if token in _WILDCARDS:
            parts.append(_WILDCARDS[token])
        elif token.startswith("[") and len(token) > 1:
            content = token[1:-1]
            if content.startswith("!"):
                content = "^" + content[1:]
            elif content.startswith("^"):
                content = "\\" + content
            parts.append("[" + content.replace("\\", "\\\\") + "]")
        else:
            parts.append(re.escape(token[-1]))
    return "".join(parts)


def _parse_line(line: str) -> tuple[str, bool, bool, bool] | None:
    """返回 (pattern, negated, directory_only, anchored)。"""
    raw = line.rstrip("\r\n")
    line = raw.rstrip(" ")
    if not line.strip() or line.lstrip().startswith("#"):
        return None
    if len(line) < len(raw) and (len(line) - len(line.rstrip("\\"))) % 2:
        line += " "  # 奇数个反斜杠只转义紧随其后的一个空格。
    negated = line.startswith("!")
    if negated or line.startswith("\\!"):
        line = line[1:]
    directory_only = line.endswith("/")
    line = line.rstrip("/")
    anchored = "/" in line
    pattern = line.removeprefix("/")
    return (pattern, negated, directory_only, anchored) if pattern else None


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
