"""最小可执行项目扩展：仅在用户显式授信后从项目根加载。

扩展是用户主动授信的本地 Python 代码，在宿主进程内运行，不提供沙箱。
默认、项目设置、路径链接、跨项目单次信任或恢复/切换都不会触发加载。

`register(registry)` 仍可只注册工具；EXT-03.2 在同一入口上增加事件 hook、
自定义 chat 命令、请求视图上下文变换和同步激活/清理回调。所有能力都先写入
临时注册表，注册或激活失败时整体跳过，不留下部分状态。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import re
import sys
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from inspect import isawaitable
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Any
from uuid import uuid4

from agent_core.events import RunEvent
from agent_core.tools import Tool, ToolRegistry

from coding_agent.config import (
    Config, project_extension_trust, project_root, read_settings,
)
from coding_agent.core.context import CompactPolicy, group_messages, should_compact
from coding_agent.core.packages import (
    MAX_EXTENSION_BYTES, PACKAGE_EXTENSION, PackageEntry, PackageError, enabled_extensions,
)

EXTENSION_RELATIVE = Path(".coding-agent/extensions/extension.py")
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
    except (OSError, RuntimeError, ValueError):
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
    tools: ToolRegistry = field(default_factory=ToolRegistry)
    root: Path | None = None
    fingerprint: bytes | None = None
    module_name: str | None = None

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
        self.active = True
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
        for callback in reversed(self.cleanup_hooks):
            try:
                self._reject_async(callback())
            except (Exception, SystemExit) as exc:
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
                if should_compact(candidate, policy, tools=tools):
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
        self.tools = ToolRegistry()
        if self.module_name is not None:
            sys.modules.pop(self.module_name, None)
            self.module_name = None
        self.active = False

    def add_tools(self, registry: ToolRegistry) -> tuple[ExtensionDiagnostic, ...]:
        if self.path is None:
            return ()
        diagnostics = []
        loaded = []
        existing = set(registry.names())
        for name in self.tools.names():
            if name in existing:
                diagnostics.append(self._warning(f"扩展工具与现有工具重名：{name}，已跳过"))
            else:
                registry.register(self.tools.get(name))
                loaded.append(name)
        diagnostics.append(_describe_extension(self, loaded))
        return tuple(diagnostics)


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


def _import(entry: Path, *, source: bytes | None = None):
    name = "_coding_agent_project_extension_" + hashlib.sha256(
        str(entry).encode("utf-8")).hexdigest()[:16]
    if source is not None:
        name += "_" + uuid4().hex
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
        if source is None:
            spec.loader.exec_module(module)
        else:
            exec(compile(source, str(entry), "exec"), module.__dict__)
    except (Exception, SystemExit) as exc:
        sys.modules.pop(name, None)
        return None, _diagnostic("warning", entry, f"扩展加载失败：{type(exc).__name__}，已跳过")
    return module, None


def _extension_entry(root: Path, config: Config) -> tuple[Path | None, tuple[ExtensionDiagnostic, ...]]:
    declared = root / EXTENSION_RELATIVE
    try:
        entry = declared.resolve(strict=True)
        if not entry.is_relative_to(root):
            return None, (_diagnostic("warning", declared, "扩展入口解析后超出项目根，已拒绝加载"),)
        if not S_ISREG(entry.stat().st_mode):
            return None, (_diagnostic("warning", declared, "扩展入口必须是文件，已跳过"),)
    except (FileNotFoundError, NotADirectoryError):
        try:
            if not S_ISDIR(declared.parent.stat().st_mode):
                return None, ()
        except (FileNotFoundError, NotADirectoryError):
            return None, ()
        except OSError:
            pass  # 父目录只用于选择诊断，入口已经确认缺失。
        return None, (_diagnostic("warning", declared, "扩展入口缺失，已跳过"),)
    except RuntimeError:
        return None, (_diagnostic("warning", declared, "无法解析扩展入口，已拒绝加载"),)
    trusted, problem = _trust(root, config)
    if not trusted:
        message = "项目扩展未获信任，未加载；可使用 --trust-project-extensions 或 trust-extensions --allow"
        info = _diagnostic("info", root, message)
        return None, (problem, info) if problem else (info,)
    return entry, ()


def _metadata_warning(root: Path) -> ExtensionDiagnostic:
    return _diagnostic("warning", root / EXTENSION_RELATIVE, "无法读取扩展入口元数据，已跳过")


def load_project_extensions(
    registry: ToolRegistry, config: Config, *, workspace: str | Path | None = None,
    runtime: ExtensionRuntime | None = None, reserved_commands: Iterable[str] = (),
    activate: bool = True,
) -> tuple[ExtensionDiagnostic, ...]:
    """把已授信项目根内的扩展注册到 registry；失败只产生诊断，不影响基础工具。"""
    workspace_path = Path(workspace if workspace is not None else config.workspace).resolve()
    root = project_root(workspace_path)
    collector = runtime if runtime is not None else ExtensionRuntime()
    collector.clear()
    collector.root = root
    try:
        entry, diagnostics = _extension_entry(root, config)
    except OSError:
        return (_metadata_warning(root),)
    if entry is None:
        return diagnostics
    try:
        size = entry.stat().st_size
    except OSError:
        return (_diagnostic("warning", entry, "无法读取扩展入口，已跳过"),)
    if size > MAX_EXTENSION_BYTES:
        return (_diagnostic("warning", entry, f"扩展入口超过 {MAX_EXTENSION_BYTES} 字节，已跳过"),)
    diagnostics = _register_entry(collector, entry, reserved_commands, activate=activate and runtime is not None)
    return diagnostics or collector.add_tools(registry)


def _register_entry(
    collector: ExtensionRuntime, entry: Path, reserved_commands: Iterable[str], *,
    activate: bool, source: bytes | None = None,
) -> tuple[ExtensionDiagnostic, ...]:
    collector.path = entry
    module, error = _import(entry, source=source)
    if error is not None:
        return (error,)
    if source is not None:
        collector.module_name = module.__name__
    api = ExtensionRegistry(collector.tools, collector, reserved_commands=reserved_commands)
    try:
        register = getattr(module, "register", None)
        if not callable(register):
            collector.clear()
            return (_diagnostic("warning", entry, "扩展缺少 register(registry) 入口，已跳过"),)
        collector._reject_async(register(api))
    except ExtensionRegistrationError as exc:
        collector.clear()
        return (_diagnostic("warning", entry, f"扩展注册失败：{exc}，已跳过"),)
    except (Exception, SystemExit) as exc:
        collector.clear()
        return (_diagnostic("warning", entry, f"扩展注册失败：{type(exc).__name__}，已跳过"),)
    if activate:
        activation_error = collector.activate()
        if activation_error is not None:
            return tuple(collector.diagnostics)
    return ()


def _describe_extension(collector: ExtensionRuntime, loaded: list[str]) -> ExtensionDiagnostic:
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
        return collector._warning("扩展未注册任何工具、命令或 hook")
    return _diagnostic("info", collector.path or Path("."), "已加载项目扩展：" + "；".join(extras))


def _refresh_project_extension(
    previous: ExtensionRuntime, config: Config, *, root: Path,
    reserved_commands: Iterable[str], reload: bool,
) -> tuple[ExtensionRuntime, tuple[ExtensionDiagnostic, ...]]:
    """在 chat 空闲时交换实例。常规输入只复查现有实例的授权。"""
    diagnostics = ()
    if previous.root != root:
        diagnostics = previous.cleanup()
        previous = ExtensionRuntime(root=root)
        reload = True
    if not reload:
        if not previous.active:
            return previous, diagnostics
        trusted, problem = _trust(root, config)
        if trusted:
            return previous, diagnostics
        revoked = previous._warning("项目扩展授权已撤销，已卸载")
        return ExtensionRuntime(root=root), (*previous.cleanup(), *((problem,) if problem else ()), revoked)

    try:
        entry, problems = _extension_entry(root, config)
    except OSError:
        entry, problems = None, (_metadata_warning(root),)
        if previous.active:
            trusted, problem = _trust(root, config)
            if trusted:
                retained = previous._warning("扩展重载失败，保留上一份可用实例")
                return previous, (*diagnostics, *problems, retained)
            if problem is not None:
                problems = (*problems, problem)
            problems = (*problems, previous._warning("项目扩展授权已撤销，已卸载"))
    if entry is None:
        return ExtensionRuntime(root=root), (*diagnostics, *previous.cleanup(), *problems)
    try:
        with entry.open("rb") as file:
            source = file.read(MAX_EXTENSION_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        removed = _diagnostic("warning", entry, "扩展入口缺失或已不是文件，已跳过")
        return ExtensionRuntime(root=root), (*diagnostics, *previous.cleanup(), removed)
    except OSError:
        problems = (_diagnostic("warning", entry, "无法读取扩展入口，已跳过"),)
    else:
        if len(source) > MAX_EXTENSION_BYTES:
            problems = (_diagnostic("warning", entry, f"扩展入口超过 {MAX_EXTENSION_BYTES} 字节，已跳过"),)
        else:
            fingerprint = hashlib.sha256(source).digest()
            if previous.path == entry and previous.fingerprint == fingerprint:
                return previous, (*diagnostics, _diagnostic("info", entry, "项目扩展无变化"))
            candidate = ExtensionRuntime(root=root, fingerprint=fingerprint)
            problems = _register_entry(candidate, entry, reserved_commands, activate=True, source=source)
            if candidate.active:
                return candidate, (*diagnostics, *previous.cleanup(), _describe_extension(candidate, candidate.tools.names()))
    if previous.active:
        problems = (*problems, _diagnostic("info", entry, "扩展重载失败，保留上一份可用实例"))
    return previous, (*diagnostics, *problems)


@dataclass
class WorkspaceExtensions:
    """运行中的工作区扩展集合，项目入口与各已启用包独立替换。"""

    local: ExtensionRuntime = field(default_factory=ExtensionRuntime)
    packages: dict[tuple[Path, str], ExtensionRuntime] = field(default_factory=dict)

    def _runtimes(self) -> tuple[ExtensionRuntime, ...]:
        return (self.local, *self.packages.values())

    @property
    def active(self) -> bool:
        return any(runtime.active for runtime in self._runtimes())

    @property
    def commands(self) -> dict[str, ExtensionCommand]:
        return {name: command for runtime in self._runtimes() for name, command in runtime.commands.items()}

    def cleanup(self) -> tuple[ExtensionDiagnostic, ...]:
        return tuple(item for runtime in reversed(self._runtimes()) for item in runtime.cleanup())

    def add_tools(self, registry: ToolRegistry) -> tuple[ExtensionDiagnostic, ...]:
        return tuple(item for runtime in self._runtimes() if runtime.active for item in runtime.add_tools(registry))

    async def emit(self, event: RunEvent) -> None:
        for runtime in self._runtimes():
            await runtime.emit(event)

    async def transform(self, messages, *, budget, tools, policy=None):
        for runtime in self._runtimes():
            messages = await runtime.transform(messages, budget=budget, tools=tools, policy=policy)
        return messages


def can_borrow_extensions(extensions: WorkspaceExtensions | ExtensionRuntime, config: Config) -> bool:
    root = project_root(Path(config.workspace))
    if isinstance(extensions, WorkspaceExtensions):
        origin = extensions.local.root
        from_disk = extensions.local.path is not None or bool(extensions.packages)
    else:
        origin = extensions.root
        from_disk = origin is not None and extensions.path is not None
        if origin is None and extensions.path is not None:
            origin = project_root(extensions.path.resolve().parent)
    if origin != root or config.trust_project_extensions is False:
        return False
    # 宿主直接注册的独立实例可带展示路径，加载器会额外标记所属项目根。
    return not from_disk or _trust(root, config)[0]


def _package_sources(
    root: Path, config: Config,
) -> tuple[dict[tuple[Path, str], tuple[PackageEntry, ...]], tuple[ExtensionDiagnostic, ...]]:
    trusted, problem = _trust(root, config)
    if not trusted:
        return {}, (problem,) if problem else ()
    sources = {}
    diagnostics = []
    for directory in dict.fromkeys(base / ".coding-agent/packages" for base in (root, Path.home().resolve())):
        try:
            for name, source in enabled_extensions(directory).items():
                sources[directory, name] = source
        except (PackageError, OSError):
            diagnostics.append(_diagnostic("warning", directory, "无法读取扩展包索引，已跳过"))
    return sources, tuple(diagnostics)


def _refresh_packages(
    group: WorkspaceExtensions, sources: dict[tuple[Path, str], tuple[PackageEntry, ...]],
    reserved_commands: tuple[str, ...], *, activate: bool, registry: ToolRegistry | None = None,
) -> tuple[ExtensionDiagnostic, ...]:
    diagnostics = []
    for key, entries in sources.items():
        previous = group.packages.get(key)
        keep_previous = previous is not None and previous.path is not None and any(
            previous.path.is_relative_to(spec.directory)
            and previous.fingerprint == bytes.fromhex(spec.fingerprint) for spec in entries
        )
        other_commands = tuple(name for existing in group._runtimes() if existing is not previous
                               for name in existing.commands)
        for index, spec in enumerate(entries[:1] if keep_previous else entries):
            declared = spec.directory / PACKAGE_EXTENSION
            try:
                entry = declared.resolve(strict=True)
                if not entry.is_relative_to(spec.directory) or not S_ISREG(entry.stat().st_mode):
                    raise ValueError("invalid extension entry")
                with entry.open("rb") as file:
                    source = file.read(MAX_EXTENSION_BYTES + 1)
                digest = hashlib.sha256(source)
                if len(source) > MAX_EXTENSION_BYTES or digest.hexdigest() != spec.fingerprint:
                    raise ValueError("invalid extension fingerprint")
            except (OSError, RuntimeError, ValueError):
                diagnostics.append(_diagnostic("warning", declared, "扩展包入口无法读取、越界或指纹不符"))
                continue
            if previous is not None and previous.path == entry and previous.fingerprint == digest.digest():
                break
            candidate = ExtensionRuntime(root=group.local.root, fingerprint=digest.digest())
            problems = _register_entry(candidate, entry, (*reserved_commands, *other_commands),
                                       activate=activate, source=source)
            if problems:
                diagnostics.extend(problems)
                continue
            if previous is not None:
                diagnostics.extend(previous.cleanup())
            group.packages[key] = candidate
            if registry is None:
                diagnostics.append(_describe_extension(candidate, candidate.tools.names()))
            else:
                diagnostics.extend(candidate.add_tools(registry))
            if index > 0:
                diagnostics.append(candidate._warning("扩展包活动版本加载失败，已回退到此前启用的版本"))
            break
        else:
            if keep_previous:
                diagnostics.append(previous._warning("扩展包重载失败，保留上一份可用实例"))
            elif previous is not None:
                diagnostics.extend(group.packages.pop(key).cleanup())
    return tuple(diagnostics)


def refresh_chat_extension(
    group: WorkspaceExtensions, config: Config, *, root: Path,
    reserved_commands: Iterable[str], reload: bool,
) -> tuple[WorkspaceExtensions, tuple[ExtensionDiagnostic, ...]]:
    diagnostics = []
    if group.local.root != root:
        diagnostics.extend(group.cleanup())
        group = WorkspaceExtensions()
        reload = True
    if reload:
        sources, problems = _package_sources(root, config)
        diagnostics.extend(problems)
        for key in reversed(tuple(group.packages)):
            if key not in sources:
                diagnostics.extend(group.packages.pop(key).cleanup())
    elif group.packages:
        trusted, problem = _trust(root, config)
        if not trusted:
            if problem is not None:
                diagnostics.append(problem)
            for runtime in reversed(group.packages.values()):
                diagnostics.extend(runtime.cleanup())
            group.packages.clear()
            diagnostics.append(_diagnostic("info", root, "项目扩展授权已撤销，已卸载扩展包"))
    package_commands = tuple(name for runtime in group.packages.values() for name in runtime.commands)
    commands = tuple(reserved_commands)
    group.local, problems = _refresh_project_extension(
        group.local, config, root=root, reserved_commands=(*commands, *package_commands), reload=reload)
    diagnostics.extend(problems)
    if reload:
        diagnostics.extend(_refresh_packages(group, sources, commands, activate=True))
        group.packages = {key: group.packages[key] for key in sources if key in group.packages}
    return group, tuple(diagnostics)


def load_workspace_extensions(
    registry: ToolRegistry, config: Config, *, workspace: str | Path | None = None,
    reserved_commands: Iterable[str] = (), activate: bool = False,
) -> tuple[WorkspaceExtensions, tuple[ExtensionDiagnostic, ...]]:
    root = project_root(Path(workspace if workspace is not None else config.workspace).resolve())
    group = WorkspaceExtensions(local=ExtensionRuntime(root=root))
    commands = tuple(reserved_commands)
    try:
        diagnostics = load_project_extensions(registry, config, workspace=root, runtime=group.local,
                                              reserved_commands=commands, activate=activate)
        sources, problems = _package_sources(root, config)
        diagnostics += problems + _refresh_packages(group, sources, commands, activate=activate, registry=registry)
    except asyncio.CancelledError:
        # 取消的候选实例自行释放，这里回收此前已激活的入口和包。
        group.cleanup()
        raise
    if not activate:
        group.cleanup()
    return group, diagnostics
