"""Trusted application injection; never part of the model's input schema."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Callable

from .bash_input import validate_arguments
from .local_bash import resolve_bash


@dataclass(frozen=True)
class BashOptions:
    operations: Callable | None = None
    shell_path: str | None = None
    command_prefix: str = ""
    spawn_hook: Callable | None = None
    spawn_hook_is_pure: bool = False

    def __post_init__(self):
        if not isinstance(self.command_prefix, str) or "\0" in self.command_prefix:
            raise ValueError("command_prefix 必须是无空字节字符串。")
        if self.operations is not None and not callable(self.operations):
            raise ValueError("operations 必须可调用。")
        if self.spawn_hook is not None and not callable(self.spawn_hook):
            raise ValueError("spawn_hook 必须可调用。")


def resolve_context(command, cwd, options=None, shell_path=None, *, project_only=False):
    options = options or BashOptions()
    if options.spawn_hook is not None and options.spawn_hook_is_pure is not True:
        raise ValueError("spawn_hook 只允许应用显式声明的同步、无副作用上下文解析函数。")
    context = {"command": options.command_prefix + "\n" + command if options.command_prefix else command, "cwd": str(Path(cwd).resolve()),
               "env": {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}}
    if options.spawn_hook:
        context = options.spawn_hook(context)
    if not isinstance(context, dict) or set(context) != {"command", "cwd", "env"}:
        raise ValueError("spawn_hook 必须返回 command/cwd/env。")
    validate_arguments({"command": context["command"]})
    if not isinstance(context["cwd"], str) or not Path(context["cwd"]).is_absolute():
        raise ValueError("实际 cwd 必须为绝对路径。")
    if not isinstance(context["env"], dict) or any(not isinstance(k, str) or not isinstance(v, str)
            or "\0" in k + v or "=" in k for k, v in context["env"].items()):
        raise ValueError("实际 env 必须是无空字节的字符串映射。")
    if project_only:
        root = str(Path(cwd).resolve(strict=True))
        context = {**context, "env": {**context["env"], "TMPDIR": root, "TEMP": root, "TMP": root}}
    return {**context, "env": dict(context["env"]),
            "shell_path": str(resolve_bash(options.shell_path or getattr(options.operations, "shell_path", None) or shell_path))}


def context_binding(context, options=None):
    options = options or BashOptions()
    return {"command": context["command"], "cwd": context["cwd"], "shell": context["shell_path"],
            "env_sha256": hashlib.sha256(json.dumps(context["env"], sort_keys=True).encode()).hexdigest(),
            "operations": "local" if options.operations is None else str(id(options.operations))}
