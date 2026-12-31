"""单个插件的注册、激活、事件、视图变换和清理，兼容旧扩展协议。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from inspect import isawaitable
from itertools import count
from pathlib import Path
import re
import sys
from typing import Any

from agent_core.events import RunEvent
from agent_core.tools import Tool, ToolRegistry

from ..core.context import CompactPolicy, group_messages, should_compact
from .diagnostics import ExtensionDiagnostic, diagnostic
from .hooks import invoke
from .types import PluginDescriptor
from .ui import PluginUI

_COMMAND_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def _reserved_keys(names: Iterable[str]) -> frozenset[str]:
    """保留名统一为不带 `/` 的小写名称，兼容 chat 的 `/help` 形式。"""
    return frozenset(
        str(name).strip().lstrip("/").lower()
        for name in names
        if str(name).strip()
    )


@dataclass(frozen=True)
class ExtensionCommandContext:
    args: str
    workspace: str
    session_id: str | None


@dataclass(frozen=True)
class ExtensionCommand:
    name: str
    description: str
    handler: Callable[[ExtensionCommandContext], Any]


class ExtensionRegistrationError(ValueError):
    """扩展声明了可安全展示的注册冲突。"""


_activation_order = count(1)


@dataclass
class ExtensionRuntime:
    """激活、事件和变换按登记顺序执行，清理按逆序执行。"""

    diagnostics: list[ExtensionDiagnostic] = field(default_factory=list)
    hooks: dict[str, list[Callable[[RunEvent], Any]]] = field(default_factory=dict)
    commands: dict[str, ExtensionCommand] = field(default_factory=dict)
    transforms: list[Callable[[list[dict[str, Any]]], Any]] = field(default_factory=list)
    activate_hooks: list[Callable[[], Any]] = field(default_factory=list)
    cleanup_hooks: list[Callable[[], Any]] = field(default_factory=list)
    descriptor: PluginDescriptor | None = None
    config_snapshot: dict | None = field(default=None, repr=False)
    ui: PluginUI | None = field(default=None, repr=False)
    prompts: dict = field(default_factory=dict)
    decisions: dict[str, list[Callable]] = field(default_factory=dict)
    guards: list[Callable[[str], Any]] = field(default_factory=list)
    active: bool = False
    path: Path | None = None
    reserved_commands: frozenset[str] = field(default_factory=frozenset)
    tools: ToolRegistry = field(default_factory=ToolRegistry)
    root: Path | None = None
    fingerprint: bytes | None = None
    module_name: str | None = None
    package_key: tuple[Path, str] | None = None
    activation_order: int = field(default=0, init=False)
    load_ms: float | None = field(default=None, init=False)

    def _runtimes(self):
        return (self,)

    def _warning(self, message: str) -> ExtensionDiagnostic:
        return diagnostic("warning", self.path or Path("."), message)

    def on_event(self, kind: str, callback: Callable[[RunEvent], Any]) -> None:
        if not isinstance(kind, str) or not kind.strip() or not callable(callback):
            raise ValueError("事件 hook 需要非空事件名和可调用对象。")
        self.hooks.setdefault(kind, []).append(callback)

    def register_command(
        self, name: str, description: str, handler: Callable[[ExtensionCommandContext], Any],
    ) -> None:
        if not isinstance(name, str) or not _COMMAND_NAME.fullmatch(name):
            raise ExtensionRegistrationError("扩展命令名必须是小写字母开头、最多 32 位的字母数字/下划线/连字符")
        if name in _reserved_keys(self.reserved_commands):
            raise ExtensionRegistrationError(f"扩展命令与内建命令重名：{name}")
        if name in self.commands:
            raise ExtensionRegistrationError(f"扩展命令重名：{name}")
        if not isinstance(description, str) or not description.strip() or not callable(handler):
            raise ExtensionRegistrationError("扩展命令需要非空描述和可调用处理函数")
        self.commands[name] = ExtensionCommand(name, description.strip(), handler)

    def register_context_transform(
        self, callback: Callable[[list[dict[str, Any]]], Any],
    ) -> None:
        if not callable(callback):
            raise ValueError("上下文变换必须是可调用对象。")
        self.transforms.append(callback)

    def on_activate(self, callback: Callable[[], Any]) -> None:
        if not callable(callback):
            raise ValueError("激活回调必须是可调用对象。")
        self.activate_hooks.append(callback)

    def on_cleanup(self, callback: Callable[[], Any]) -> None:
        if not callable(callback):
            raise ValueError("清理回调必须是可调用对象。")
        self.cleanup_hooks.append(callback)

    @staticmethod
    def _reject_async(result: Any) -> None:
        if isawaitable(result):
            close = getattr(result, "close", None)
            if close is not None:
                close()
            raise TypeError("生命周期回调必须是同步函数")

    def activate(self) -> ExtensionDiagnostic | None:
        """激活一次；失败时清空全部能力，避免半注册状态。"""
        if self.active:
            return None
        self.active = True
        self.activation_order = next(_activation_order)
        try:
            for callback in self.activate_hooks:
                self._reject_async(callback())
        except asyncio.CancelledError:
            self.cleanup()
            raise
        except (Exception, SystemExit) as exc:
            diagnostic = self._warning(f"扩展激活失败：{type(exc).__name__}，已跳过")
            self.diagnostics.append(diagnostic)
            self.cleanup()
            return diagnostic
        return None

    def cleanup(self) -> tuple[ExtensionDiagnostic, ...]:
        """按激活逆序清理；单个清理失败只记录，不传播。"""
        if not self.active:
            self.clear()
            return ()
        self.active = False
        added: list[ExtensionDiagnostic] = []
        for callback in reversed(tuple(self.cleanup_hooks)):
            try:
                self._reject_async(callback())
            except (Exception, SystemExit, asyncio.CancelledError) as exc:
                diagnostic = self._warning(f"扩展清理失败：{type(exc).__name__}，已忽略")
                self.diagnostics.append(diagnostic)
                added.append(diagnostic)
        self.clear()
        return tuple(added)

    async def emit(self, event: RunEvent) -> None:
        """按登记顺序分发事件；失败 hook 只停用自身，不影响运行。"""
        for callback in list(self.hooks.get(event.kind, ())):
            try:
                # 每个 hook 收到独立事件副本；改 data 不会泄漏到外层或其他 hook。
                await invoke(callback, replace(event, data=deepcopy(event.data)))
            except (Exception, SystemExit) as exc:
                self.diagnostics.append(
                    self._warning(f"扩展事件回调失败：{type(exc).__name__}，已停用"))
                try:
                    self.hooks[event.kind].remove(callback)
                except ValueError:
                    pass

    async def transform(
        self, messages: list[dict[str, Any]], *, budget: int, tools: list[dict[str, Any]] | None,
        policy: CompactPolicy | None = None,
    ) -> list[dict[str, Any]]:
        """只变换请求视图副本；非法、越预算或异常时保留上一份有效视图。"""
        if policy is not None and policy.input_token_budget != budget:
            raise ValueError("扩展变换与请求的输入预算不一致")
        policy = policy or CompactPolicy(budget)
        current = messages
        for callback in list(self.transforms):
            try:
                candidate = callback(deepcopy(current))
                if isawaitable(candidate):
                    candidate = await candidate
                if candidate is None:
                    continue
                if not isinstance(candidate, list) or any(
                        not isinstance(message, dict) for message in candidate):
                    raise ValueError("变换必须返回消息字典列表")
                if not candidate:
                    raise ValueError("变换结果不能为空")
                group_messages(candidate)
                if await policy.calculate(should_compact, candidate, policy, tools=tools):
                    raise ValueError("变换结果超过输入预算")
            except (Exception, SystemExit) as exc:
                self.diagnostics.append(
                    self._warning(f"扩展上下文变换失败：{type(exc).__name__}，已忽略"))
                try:
                    self.transforms.remove(callback)
                except ValueError:
                    pass
            else:
                current = candidate
        return current

    def clear(self) -> None:
        self.fingerprint = None
        self.config_snapshot = None
        if self.ui is not None:
            self.ui.close()
            self.ui = None
        self.prompts.clear()
        self.guards.clear()
        self.decisions.clear()
        self.hooks.clear()
        self.commands.clear()
        self.transforms.clear()
        self.activate_hooks.clear()
        self.cleanup_hooks.clear()
        self.tools = ToolRegistry()
        if self.module_name is not None:
            sys.modules.pop(self.module_name, None)
            self.module_name = None
        self.active = False

    def conflicts(self):
        from ..builtin.registry import RESERVED_TOOLS
        return next((n for n in self.tools.names() if n in RESERVED_TOOLS or n.startswith("mcp__")), None)

    def add_tools(self, registry: ToolRegistry) -> tuple[ExtensionDiagnostic, ...]:
        if self.path is None:
            return ()
        if name := self.conflicts():
            self.cleanup()
            return (self._warning(f"扩展工具与保留工具重名：{name}"),)
        diagnostics = []
        loaded = []
        existing = set(registry.names())
        for name in self.tools.names():
            if name in existing:
                diagnostics.append(self._warning(f"扩展工具与现有工具重名：{name}，已跳过"))
            else:
                registry.register(self.tools.get(name))
                loaded.append(name)
        diagnostics.append(self.describe(loaded))
        return tuple(diagnostics)

    def describe(self, loaded: list[str]) -> ExtensionDiagnostic:
        extras = []
        if loaded:
            extras.append("工具 " + "、".join(loaded))
        if self.commands:
            extras.append("命令 " + "、".join("/" + name for name in self.commands))
        hook_count = sum(len(callbacks) for callbacks in self.hooks.values())
        if hook_count:
            extras.append(f"事件 hook {hook_count} 个")
        if self.prompts:
            extras.append(f"提示段 {len(self.prompts)} 个")
        if self.guards or self.decisions:
            extras.append("决策 Hook")
        if self.transforms:
            extras.append(f"上下文变换 {len(self.transforms)} 个")
        if not extras:
            return self._warning("扩展未注册任何工具、命令或 hook")
        return diagnostic("info", self.path or Path("."), "已加载项目扩展：" + "；".join(extras))


class ExtensionRegistry:
    """传给 `register` 的兼容门面：工具入口不变，新增能力只写入运行时。"""

    def __init__(
        self, tools: ToolRegistry, runtime: ExtensionRuntime, *,
        reserved_commands: Iterable[str] = (),
    ) -> None:
        self.tools = tools
        self.runtime = runtime
        from ..builtin.registry import RESERVED_COMMANDS
        self.runtime.reserved_commands = _reserved_keys(reserved_commands) | RESERVED_COMMANDS

    def register(self, tool: Tool) -> Tool:
        if not isinstance(tool, Tool):
            raise TypeError("扩展只能注册 Tool 实例")
        from ..builtin.registry import RESERVED_TOOLS
        if tool.name in RESERVED_TOOLS or tool.name.startswith("mcp__"):
            raise ExtensionRegistrationError(f"扩展工具与保留工具重名：{tool.name}")
        return self.tools.register(tool)

    def get(self, name: str) -> Tool:
        return self.tools.get(name)

    def names(self) -> list[str]:
        return self.tools.names()

    def schemas(self) -> list[dict[str, Any]]:
        return self.tools.schemas()

    def on_event(self, kind: str, callback: Callable[[RunEvent], Any]) -> None:
        self.runtime.on_event(kind, callback)

    def register_command(
        self, name: str, description: str, handler: Callable[[ExtensionCommandContext], Any],
    ) -> None:
        self.runtime.register_command(name, description, handler)

    def register_context_transform(
        self, callback: Callable[[list[dict[str, Any]]], Any],
    ) -> None:
        self.runtime.register_context_transform(callback)

    def on_activate(self, callback: Callable[[], Any]) -> None:
        self.runtime.on_activate(callback)

    def on_cleanup(self, callback: Callable[[], Any]) -> None:
        self.runtime.on_cleanup(callback)
