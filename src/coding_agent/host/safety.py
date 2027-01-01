"""编程工具的路径与命令安全检查。

read、edit、write 解析真实路径后检查目标是否位于工作区内。
bash 命令按 DENY、ASK、ALLOW 的优先级分类，匹配前统一大小写。
ASK 表示需要审批；当前工具返回审批标记，不执行命令。
ASK 可通过显式、绑定请求的人工审批入口处理；命令规则检查不构成文件系统沙箱。
"""

from __future__ import annotations
from pathlib import Path
import re
import shlex
from fnmatch import fnmatchcase
from dataclasses import dataclass
from enum import Enum


PROTECTED_NAMES = (
    ".git", ".agent-sessions", "*.security.json", "*.security.lock", ".ssh", ".aws", ".gnupg", ".env", ".env.*", ".netrc", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "id_ecdsa", "*.key", "*.pem", "*.p12", "*.pfx",
    ".coding-agent/stop", ".coding-agent/settings.json", ".coding-agent/auth.json", ".coding-agent/sessions", ".coding-agent/packages",
)


def protected(path: Path) -> bool:
    parts = [part.casefold() for part in path.parts]
    if any(parent == ".coding-agent" and name.startswith("stop-") for parent, name in zip(parts, parts[1:])):
        return True
    return any(fnmatchcase(part, pattern) for part in parts for pattern in PROTECTED_NAMES if "/" not in pattern) or any(
        f"{left}/{right}" in PROTECTED_NAMES for left, right in zip(parts, parts[1:])
    )


class Decision(Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


# 直接拒绝，不给商量
DENY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-rf\s+/(?:\s|$)"),
    re.compile(r"\bgit\s+push\s+.*--force\b"),
    re.compile(r"\bmkfs\b"),
    re.compile(r"\bdd\s+if=.*of=/dev/"),
    re.compile(r":\(\)\s*\{.*\}\s*;\s*:"),
)

# 停下来问一次的
ASK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\b"),
    re.compile(r"\bgit\s+(?:reset|checkout)\s+--hard\b"),
    re.compile(r"\b(?:pip|uv|npm|pnpm)\s+(?:install|add)\b"),
    re.compile(r"\bnpm\s+i\b"),
    re.compile(r"\b(?:del|erase|rmdir|rd|remove-item)\b"),
)


@dataclass
class SafetyPolicy:
    workspace_root: str
    full_access: bool = False

    def check_path(self, target, *, expected: Path | None = None) -> Decision:
        """解析真实路径，判断目标是否位于工作区内。"""
        try:
            root = Path(self.workspace_root).resolve(strict=True)
            if not root.is_dir():
                return Decision.DENY

            target_path = Path(target)
            if not target_path.is_absolute():
                target_path = root / target_path

            resolved = target_path.resolve()
            if expected is not None and resolved != expected:
                return Decision.DENY
            if protected(target_path) or protected(resolved):
                return Decision.DENY
            if self.full_access or resolved.is_relative_to(root):
                return Decision.ALLOW

            return Decision.DENY
        except (OSError, RuntimeError, ValueError):
            return Decision.DENY

    def check_command(self, command: str) -> Decision:
        """先拒绝危险命令，再识别需要审批的命令。"""
        if not isinstance(command, str) or not command.strip():
            return Decision.DENY

        normalized = command.strip().casefold()

        # Inspect quoted words and shell lists as well as the original text.
        try:
            lexer = shlex.shlex(normalized, posix=True, punctuation_chars=";&|()")
            lexer.whitespace_split = True
            lexer.commenters = ""
            words = list(lexer)
        except ValueError:
            return Decision.DENY
        canonical = " ".join(words)
        normalized += "\n" + canonical
        for pattern in DENY_PATTERNS:
            if pattern.search(normalized):
                return Decision.DENY

        ask = False
        # Bound inspections of ambiguous compound inputs.
        remaining = 32768
        for i, word in enumerate(words):
            program = word.rsplit("/", 1)[-1]
            if program not in {"rm", "git", "npm", "pnpm", "pip", "pip3", "uv"}:
                continue
            args = []
            for j in range(i + 1, len(words)):
                remaining -= 1
                if remaining < 0:
                    return Decision.DENY
                arg = words[j]
                if arg and arg[0] in ";&|()":
                    break
                args.append(arg)
            if program == "rm":
                flags = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
                if ("r" in flags or "--recursive" in args) and ("f" in flags or "--force" in args) and any(
                    re.fullmatch(r"/+(?:\./*)*", a) for a in args
                ):
                    return Decision.DENY
            elif program == "git":
                if "push" in args and any(a in {"-f", "--force", "--force-with-lease"} for a in args):
                    return Decision.DENY
                ask |= "reset" in args and "--hard" in args
            else:
                ask |= bool(set(args) & {"i", "install", "add", "ci", "install-test"})
        if ask:
            return Decision.ASK
        for pattern in ASK_PATTERNS:
            if pattern.search(normalized):
                return Decision.ASK

        return Decision.ALLOW


# 只从用户消息识别明确的项目内写入要求。作用范围为已绑定工作区。
_PROJECT_ONLY = re.compile(
    r"(?:仅|只)(?:允许|能|可|限)?(?:在|向)?(?:当前|此|该|本|指定的?)?(?:项目|工程|工作区|仓库|目录)"
    r"(?:根?目录)?(?:中|内|下)(?:进行)?(?:写|创建|新增|修改|操作|生成|保存|删除|读写)"
    r"|(?:仅|只)(?:允许|能|可|限)?(?:在)?(?:当前|此|该|本)?(?:项目|工作区|仓库)(?:目录)?内(?:[。，,！!]|$)"
    r"|(?:仅|只)(?:能|可|允许)?(?:在|向)[^，。；\n]{1,160}目录(?:内|下)(?:写|创建|新增|修改|操作|生成|保存|删除|读写)"
    r"|(?:写入范围|文件写入范围)[:：](?:仅限)?(?:项目|工作区|仓库)(?:目录)?(?:内)?"
    r"|(?:禁止|不得|不要|不允许)在(?:项目|工作区|仓库|此|该)(?:目录)?(?:之|以)?外(?:写|创建|生成|修改|删除|操作)"
    r"|(?:只能|仅能|只允许|仅允许|必须)(?:在|向)(?:当前|此|本|该)?(?:项目|仓库|工程|工作区)(?:根?目录)?(?:内|下)"
    r"|(?:禁止|不得|不要)(?:写入|修改|删除|创建)(?:项目|工作区|仓库)(?:目录)?(?:之|以)?外"
    r"|(?:write|create|modify)files?only(?:in|inside|within)(?:the)?(?:project|workspace|repository)"
    r"|only(?:write|create|modify)(?:files?)?(?:in|inside|within)(?:the)?(?:project|workspace|repository)",
    re.I,
)


def project_only(messages):
    from coding_agent.host.session.input_history import display_user_message

    return any(m["role"] == "user" and _PROJECT_ONLY.search(re.sub(r"\s+", "", display_user_message(m)))
               for m in messages)
