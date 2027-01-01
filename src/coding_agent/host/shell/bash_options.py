"""Trusted application injection; never part of the model's input schema."""
from dataclasses import dataclass
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Callable

from coding_agent.host.settings import credential_env_names
from coding_agent.host.disk import run_disk
from coding_agent.host.shell.bash_input import validate_arguments
from coding_agent.host.shell.local_bash import isolated_environment, resolve_bash


@dataclass(frozen=True)
class BashOptions:
    operations: Callable | None = None
    shell_path: str | None = None
    command_prefix: str = ""
    spawn_hook: Callable | None = None
    spawn_hook_is_pure: bool = False
    max_output_bytes: int = 64 * 1024 * 1024
    sandbox_max_processes: int | None = None
    sandbox_file_bytes: int | None = None
    sandbox_tmp_bytes: int | None = None

    @property
    def sandbox_limits(self):
        return {key: value for key, value in (("nproc", self.sandbox_max_processes),
                                              ("fsize", self.sandbox_file_bytes),
                                              ("tmpfs", self.sandbox_tmp_bytes)) if value is not None}

    def __post_init__(self):
        for key, limit in self.sandbox_limits.items():
            if type(limit) is not int or not 1 <= limit < 2**63:
                raise ValueError(f"受限命令 {key} 上限必须是正整数且小于 2^63。")
        if type(self.max_output_bytes) is not int or self.max_output_bytes < 1:
            raise ValueError("max_output_bytes 必须是正整数。")
        if not isinstance(self.command_prefix, str) or "\0" in self.command_prefix:
            raise ValueError("command_prefix 必须是无空字节字符串。")
        if self.operations is not None and not callable(self.operations):
            raise ValueError("operations 必须可调用。")
        if self.spawn_hook is not None and not callable(self.spawn_hook):
            raise ValueError("spawn_hook 必须可调用。")


async def resolve_context(command, cwd, options=None, shell_path=None, *, project_only=False):
    options = options or BashOptions()
    if options.spawn_hook is not None and options.spawn_hook_is_pure is not True:
        raise ValueError("spawn_hook 只允许应用显式声明的同步、无副作用上下文解析函数。")
    blocked = {name.upper() for name in await run_disk(credential_env_names)}

    def filtered(env):
        return {k: v for k, v in env.items() if k.upper() not in blocked}

    context = {"command": options.command_prefix + "\n" + command if options.command_prefix else command, "cwd": str(Path(cwd).resolve()),
               "env": {**filtered(os.environ), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}}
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
        env = {**context["env"], "TMPDIR": root, "TEMP": root, "TMP": root}
        context = {**context, "env": isolated_environment(env) if sys.platform == "linux" else env}
    return {**context, "env": filtered(context["env"]),
            "shell_path": str(resolve_bash(options.shell_path or getattr(options.operations, "shell_path", None) or shell_path))}


def context_binding(context, options=None):
    options = options or BashOptions()
    operations = "local" if options.operations is None else str(id(options.operations))
    if options.max_output_bytes != BashOptions.max_output_bytes:
        operations += f"/bytes={options.max_output_bytes}"
    for key, limit in options.sandbox_limits.items():
        operations += f"/{key}={limit}"
    return {"command": context["command"], "cwd": context["cwd"], "shell": context["shell_path"],
            "env_sha256": hashlib.sha256(json.dumps(context["env"], sort_keys=True).encode()).hexdigest(),
            "operations": operations}
