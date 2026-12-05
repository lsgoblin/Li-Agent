"""最小可执行项目扩展：仅在用户显式授信后从项目根加载。

扩展是用户主动授信的本地 Python 代码，在宿主进程内运行，不提供沙箱。
默认、项目设置、路径链接、跨项目单次信任或恢复/切换都不会触发加载。

`register(registry)` 仍可只注册工具；EXT-03.2 在同一入口上增加事件 hook、
自定义 chat 命令、请求视图上下文变换和同步激活/清理回调。所有能力都先写入
临时注册表，注册或激活失败时整体跳过，不留下部分状态。
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from inspect import isawaitable
from pathlib import Path
from typing import Any

from agent_core.events import RunEvent
from agent_core.tools import Tool, ToolRegistry

from coding_agent.config import (
    Config, project_extension_trust, project_root, read_settings,
)
from coding_agent.core.context import CompactPolicy, group_messages, should_compact

EXTENSION_RELATIVE = Path(".coding-agent/extensions/extension.py")
MAX_EXTENSION_BYTES = 256 * 1024
_COMMAND_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def _reserved_keys(names: Iterable[str]) -> frozenset[str]:
    """保留名统一为不带 `/` 的小写名称，兼容 chat 的 `/help` 形式。"""
    return frozenset(
        str(name).strip().lstrip("/").lower()
        for name in names
        if str(name).strip()
    )


@dataclass(frozen=True)
class ExtensionDiagnostic:
    kind: str
    path: Path
    message: str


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


def format_extension_diagnostic(diagnostic: ExtensionDiagnostic) -> str:
    return f"{diagnostic.kind}: {diagnostic.path}: {diagnostic.message}"


def _diagnostic(kind: str, path: Path, message: str) -> ExtensionDiagnostic:
    return ExtensionDiagnostic(kind, Path(path), message)


def _trust(root: Path, config: Config) -> tuple[bool, ExtensionDiagnostic | None]:
    path = Path.home() / ".coding-agent/settings.json"
    try:
        return project_extension_trust(root, read_settings(path), config.trust_project_extensions), None
    except ValueError:
        return False, _diagnostic("warning", path, "用户信任设置无法读取，按未授权处理")


@dataclass
class ExtensionRuntime:
    """一次加载收集到的能力；激活、事件、变换和清理都按登记顺序执行。"""

    diagnostics: list[ExtensionDiagnostic] = field(default_factory=list)
    hooks: dict[str, list[Callable[[RunEvent], Any]]] = field(default_factory=dict)
    commands: dict[str, ExtensionCommand] = field(default_factory=dict)
    transforms: list[Callable[[list[dict[str, Any]]], Any]] = field(default_factory=list)
    activate_hooks: list[Callable[[], Any]] = field(default_factory=list)
    cleanup_hooks: list[Callable[[], Any]] = field(default_factory=list)
    active: bool = False
    path: Path | None = None
    reserved_commands: frozenset[str] = field(default_factory=frozenset)

    def _warning(self, message: str) -> ExtensionDiagnostic:
        return _diagnostic("warning", self.path or Path("."), message)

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
        try:
            for callback in self.activate_hooks:
                self._reject_async(callback())
        except Exception as exc:
            diagnostic = self._warning(f"扩展激活失败：{type(exc).__name__}，已跳过")
            self.diagnostics.append(diagnostic)
            self.clear()
            return diagnostic
        self.active = True
        return None

    def cleanup(self) -> tuple[ExtensionDiagnostic, ...]:
        """按激活逆序清理；单个清理失败只记录，不传播。"""
        if not self.active:
            self.clear()
            return ()
        self.active = False
        added: list[ExtensionDiagnostic] = []
        for callback in reversed(self.cleanup_hooks):
            try:
                self._reject_async(callback())
            except Exception as exc:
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
                result = callback(replace(event, data=deepcopy(event.data)))
                if isawaitable(result):
                    await result
            except Exception as exc:
                self.diagnostics.append(
                    self._warning(f"扩展事件回调失败：{type(exc).__name__}，已停用"))
                try:
                    self.hooks[event.kind].remove(callback)
                except ValueError:
                    pass

    async def transform(
        self, messages: list[dict[str, Any]], *, budget: int, tools: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """只变换请求视图副本；非法、越预算或异常时保留上一份有效视图。"""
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
                if should_compact(candidate, CompactPolicy(input_token_budget=budget), tools=tools):
                    raise ValueError("变换结果超过输入预算")
            except Exception as exc:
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
        self.hooks.clear()
        self.commands.clear()
        self.transforms.clear()
        self.activate_hooks.clear()
        self.cleanup_hooks.clear()
        self.active = False


class ExtensionRegistry:
    """传给 `register` 的兼容门面：工具入口不变，新增能力只写入运行时。"""

    def __init__(
        self, tools: ToolRegistry, runtime: ExtensionRuntime, *,
        reserved_commands: Iterable[str] = (),
    ) -> None:
        self.tools = tools
        self.runtime = runtime
        self.runtime.reserved_commands = _reserved_keys(reserved_commands)

    def register(self, tool: Tool) -> Tool:
        if not isinstance(tool, Tool):
            raise TypeError("扩展只能注册 Tool 实例")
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


def _import(entry: Path):
    name = "_coding_agent_project_extension_" + hashlib.sha256(
        str(entry).encode("utf-8")).hexdigest()[:16]
    module = sys.modules.get(name)
    if module is not None:
        return module, None
    try:
        spec = importlib.util.spec_from_file_location(name, entry)
    except (ValueError, OSError):
        spec = None
    if spec is None or spec.loader is None:
        return None, _diagnostic("warning", entry, "无法创建扩展加载器，已跳过")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        return None, _diagnostic("warning", entry, f"扩展加载失败：{type(exc).__name__}，已跳过")
    return module, None


def load_project_extensions(
    registry: ToolRegistry, config: Config, *, workspace: str | Path | None = None,
    runtime: ExtensionRuntime | None = None, reserved_commands: Iterable[str] = (),
    activate: bool = True,
) -> tuple[ExtensionDiagnostic, ...]:
    """把已授信项目根内的扩展注册到 registry；失败只产生诊断，不影响基础工具。"""
    workspace_path = Path(workspace if workspace is not None else config.workspace).resolve()
    root = project_root(workspace_path)
    declared = root / EXTENSION_RELATIVE
    collector = runtime if runtime is not None else ExtensionRuntime()
    collector.clear()
    if not declared.exists() and not declared.is_symlink():
        if declared.parent.is_dir():
            return (_diagnostic("warning", declared, "扩展入口缺失，已跳过"),)
        return ()
    entry = declared.resolve()
    collector.path = entry
    if not entry.is_relative_to(root):
        return (_diagnostic("warning", declared, "扩展入口解析后超出项目根，已拒绝加载"),)
    if not entry.is_file():
        return (_diagnostic("warning", declared, "扩展入口必须是文件，已跳过"),)
    trusted, problem = _trust(root, config)
    if not trusted:
        message = "项目扩展未获信任，未加载；可使用 --trust-project-extensions 或 trust-extensions --allow"
        return (problem, _diagnostic("info", root, message)) if problem else (
            _diagnostic("info", root, message),)
    try:
        size = entry.stat().st_size
    except OSError:
        return (_diagnostic("warning", entry, "无法读取扩展入口，已跳过"),)
    if size > MAX_EXTENSION_BYTES:
        return (_diagnostic("warning", entry, f"扩展入口超过 {MAX_EXTENSION_BYTES} 字节，已跳过"),)
    module, error = _import(entry)
    if error is not None:
        return (error,)
    register = getattr(module, "register", None)
    if not callable(register):
        return (_diagnostic("warning", entry, "扩展缺少 register(registry) 入口，已跳过"),)
    scratch = ToolRegistry()
    api = ExtensionRegistry(scratch, collector, reserved_commands=reserved_commands)
    try:
        register(api)
    except ExtensionRegistrationError as exc:
        collector.clear()
        return (_diagnostic("warning", entry, f"扩展注册失败：{exc}，已跳过"),)
    except Exception as exc:
        collector.clear()
        return (_diagnostic("warning", entry, f"扩展注册失败：{type(exc).__name__}，已跳过"),)
    if activate and runtime is not None:
        activation_error = collector.activate()
        if activation_error is not None:
            return (activation_error,)
    diagnostics = []
    loaded = []
    for name in scratch.names():
        if name in registry.names():
            diagnostics.append(_diagnostic("warning", entry, f"扩展工具与现有工具重名：{name}，已跳过"))
            continue
        registry.register(scratch.get(name))
        loaded.append(name)
    extras = []
    if loaded:
        extras.append("工具 " + "、".join(loaded))
    if collector.commands:
        extras.append("命令 " + "、".join("/" + name for name in collector.commands))
    hook_count = sum(len(callbacks) for callbacks in collector.hooks.values())
    if hook_count:
        extras.append(f"事件 hook {hook_count} 个")
    if collector.transforms:
        extras.append(f"上下文变换 {len(collector.transforms)} 个")
    if not extras:
        diagnostics.append(_diagnostic("warning", entry, "扩展未注册任何工具、命令或 hook"))
        return tuple(diagnostics)
    diagnostics.append(_diagnostic("info", entry, "已加载项目扩展：" + "；".join(extras)))
    return tuple(diagnostics)
