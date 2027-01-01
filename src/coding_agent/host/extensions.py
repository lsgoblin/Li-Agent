"""最小可执行项目扩展：仅在用户显式授信后从项目根加载。

扩展是用户主动授信的本地 Python 代码，在宿主进程内运行，不提供沙箱。
默认、项目设置、路径链接、跨项目单次信任或恢复/切换都不会触发加载。

`register(registry)` 仍可只注册工具；EXT-03.2 在同一入口上增加事件 hook、
自定义 chat 命令、请求视图上下文变换和同步激活/清理回调。所有能力都先写入
临时注册表，注册或激活失败时整体跳过，不留下部分状态。
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
from stat import S_ISDIR, S_ISREG

from agent_core.events import RunEvent
from agent_core.tools import ToolRegistry

from coding_agent.host.config import Config, project_root
from coding_agent.plugin_runtime.diagnostics import (
    ExtensionDiagnostic, diagnostic as _diagnostic, format_extension_diagnostic,
)
from coding_agent.plugin_runtime.discovery import configured, package_id
from coding_agent.plugin_runtime.instance import (
    ExtensionCommand, ExtensionCommandContext, ExtensionRegistrationError, ExtensionRegistry,
)
from coding_agent.plugin_runtime.loader import register_entry
from coding_agent.host.extension_access import ExtensionRuntime, refresh_plugins
from coding_agent.host.trust import plugin_current, project_trust
from coding_agent.host.packages import (
    MAX_EXTENSION_BYTES, PACKAGE_EXTENSION, PackageEntry, PackageError, enabled_extensions,
)

# 兼容旧扩展的 Python 导入，候选实例和注册表由 plugin_runtime 统一管理。
__all__ = [
    "EXTENSION_RELATIVE", "ExtensionCommand", "ExtensionCommandContext", "ExtensionDiagnostic",
    "ExtensionRegistrationError", "ExtensionRegistry", "ExtensionRuntime", "WorkspaceExtensions",
    "can_borrow_extensions", "extensions_authorized", "format_extension_diagnostic",
    "load_project_extensions", "load_workspace_extensions", "refresh_chat_extension", "sources_current",
]

EXTENSION_RELATIVE = Path(".coding-agent/extensions/extension.py")


def _extension_entry(root: Path, config: Config) -> tuple[Path | None, tuple[ExtensionDiagnostic, ...]]:
    if not configured(config, "project.legacy"):
        return None, ()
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
    trusted, problem = project_trust(root, config)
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
    activate: bool = True, publish: bool = True,
) -> tuple[ExtensionDiagnostic, ...]:
    """把已授信项目根内的扩展注册到 registry；失败只产生诊断，不影响基础工具。"""
    workspace_path = Path(workspace if workspace is not None else config.workspace).resolve()
    root = project_root(workspace_path)
    collector = runtime if runtime is not None else ExtensionRuntime()
    collector.cleanup()
    collector.root = root
    collector.package_key = None
    try:
        entry, diagnostics = _extension_entry(root, config)
    except OSError:
        return (_metadata_warning(root),)
    if entry is None:
        return diagnostics
    try:
        with entry.open("rb") as file:
            source = file.read(MAX_EXTENSION_BYTES + 1)
    except OSError:
        return (_diagnostic("warning", entry, "无法读取扩展入口，已跳过"),)
    if len(source) > MAX_EXTENSION_BYTES:
        return (_diagnostic("warning", entry, f"扩展入口超过 {MAX_EXTENSION_BYTES} 字节，已跳过"),)
    collector.fingerprint = hashlib.sha256(source).digest()
    diagnostics = register_entry(collector, entry, reserved_commands, source=source,
                                  activate=activate and runtime is not None)
    if not diagnostics and not project_trust(root, config)[0]:
        return (*collector.cleanup(), collector._warning("项目扩展授权已失效，已卸载"))
    result = diagnostics or (collector.add_tools(registry) if publish else ())
    if runtime is None:
        collector.clear()
    return result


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
    if not configured(config, "project.legacy"):
        return ExtensionRuntime(root=root), (*diagnostics, *previous.cleanup())
    if not reload:
        if not previous.active:
            return previous, diagnostics
        trusted, problem = project_trust(root, config)
        if trusted:
            return previous, diagnostics
        revoked = previous._warning("项目扩展授权已撤销，已卸载")
        return ExtensionRuntime(root=root), (*previous.cleanup(), *((problem,) if problem else ()), revoked)

    try:
        entry, problems = _extension_entry(root, config)
    except OSError:
        entry, problems = None, (_metadata_warning(root),)
        if previous.active:
            trusted, problem = project_trust(root, config)
            if trusted:
                retained = previous._warning("扩展重载失败，保留上一份可用实例，入口未恢复前禁止调用")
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
            if previous.active and previous.path == entry and previous.fingerprint == fingerprint:
                return previous, (*diagnostics, _diagnostic("info", entry, "项目扩展无变化"))
            candidate = ExtensionRuntime(root=root, fingerprint=fingerprint)
            problems = register_entry(candidate, entry, reserved_commands, activate=True, source=source)
            if not project_trust(root, config)[0]:
                return ExtensionRuntime(root=root), (*diagnostics, *problems, *candidate.cleanup(),
                                                     *previous.cleanup(), candidate._warning("项目扩展授权已失效，已卸载"))
            if candidate.active:
                return candidate, (*diagnostics, *previous.cleanup(), candidate.describe(candidate.tools.names()))
    if previous.active:
        problems = (*problems, _diagnostic("info", entry, "扩展重载失败，保留上一份可用实例，入口未恢复前禁止调用"))
    return previous, (*diagnostics, *problems)


@dataclass
class WorkspaceExtensions:
    """运行中的工作区扩展集合，项目入口与各已启用包独立替换。"""

    local: ExtensionRuntime = field(default_factory=ExtensionRuntime)
    packages: dict[tuple[Path, str], ExtensionRuntime] = field(default_factory=dict)
    plugins: dict[str, ExtensionRuntime] = field(default_factory=dict)

    def _runtimes(self) -> tuple[ExtensionRuntime, ...]:
        return (self.local, *self.packages.values(), *self.plugins.values())

    @property
    def active(self) -> bool:
        return any(runtime.active for runtime in self._runtimes())

    @property
    def commands(self) -> dict[str, ExtensionCommand]:
        return {name: command for runtime in self._runtimes() for name, command in runtime.commands.items()}

    def cleanup(self) -> tuple[ExtensionDiagnostic, ...]:
        ordered = sorted(self._runtimes(), key=lambda runtime: runtime.activation_order, reverse=True)
        return tuple(item for runtime in ordered for item in runtime.cleanup())

    def add_tools(self, registry: ToolRegistry) -> tuple[ExtensionDiagnostic, ...]:
        return tuple(item for runtime in self._runtimes() if runtime.active for item in runtime.add_tools(registry))

    async def emit(self, event: RunEvent) -> None:
        for runtime in self._runtimes():
            await runtime.emit(event)

    async def transform(self, messages, *, budget, tools, policy=None):
        for runtime in self._runtimes():
            messages = await runtime.transform(messages, budget=budget, tools=tools, policy=policy)
        return messages


def sources_current(extensions) -> bool:
    """保留重载失败的诊断和清理能力，但不允许继续分发旧代码。"""
    for item in extensions._runtimes():
        if item.fingerprint is None:
            continue
        path = item.path
        try:
            if not path or path.resolve(strict=True) != path or not path.is_file():
                return False
            with path.open("rb") as stream:
                source = stream.read(MAX_EXTENSION_BYTES + 1)
            if len(source) > MAX_EXTENSION_BYTES or hashlib.sha256(source).digest() != item.fingerprint:
                return False
        except (OSError, RuntimeError):
            return False
    return True


def can_borrow_extensions(extensions: WorkspaceExtensions | ExtensionRuntime, config: Config) -> bool:
    # 预览只完成注册。整组或单实例均须由执行轮次按当前授权重新加载并激活。
    if config.isolate_plugins and any(r.active or r.module_name for r in extensions._runtimes()):
        return False
    if any(r.module_name is not None and not r.active for r in extensions._runtimes()):
        return False
    return extensions_authorized(extensions, config)


def extensions_authorized(extensions: WorkspaceExtensions | ExtensionRuntime, config: Config) -> bool:
    """预览和执行共用来源、选择、配置及授权检查。"""
    root = project_root(Path(config.workspace))
    if isinstance(extensions, WorkspaceExtensions):
        origin = extensions.local.root
        if any(not plugin_current(r, config, root) for r in extensions.plugins.values()):
            return False
        if extensions.local.path and not configured(config, "project.legacy"):
            return False
        from_disk = extensions.local.path is not None or bool(extensions.packages)
    else:
        origin = extensions.root
        if extensions.descriptor is not None and not plugin_current(extensions, config, root):
            return False
        from_disk = origin is not None and extensions.path is not None
        if from_disk and extensions.descriptor is None and extensions.package_key is None:
            if not configured(config, "project.legacy"):
                return False
        if origin is None and extensions.path is not None:
            origin = project_root(extensions.path.resolve().parent)
    if origin != root or config.trust_project_extensions is False:
        return False
    if isinstance(extensions, ExtensionRuntime) and extensions.package_key is not None:
        sources, _ = _package_sources(root, config)
        return _package_matches(extensions, sources.get(extensions.package_key, ()))
    if isinstance(extensions, WorkspaceExtensions) and extensions.packages:
        sources, _ = _package_sources(root, config)
        return all(_package_matches(runtime, sources.get(key, ())) for key, runtime in extensions.packages.items())
    # 宿主直接注册的独立实例可带展示路径，加载器会额外标记所属项目根。
    return not from_disk or project_trust(root, config)[0]


def _package_sources(
    root: Path, config: Config,
) -> tuple[dict[tuple[Path, str], tuple[PackageEntry, ...]], tuple[ExtensionDiagnostic, ...]]:
    trusted, problem = project_trust(root, config)
    if not trusted:
        return {}, (problem,) if problem else ()
    sources = {}
    diagnostics = []
    for directory in dict.fromkeys(base / ".coding-agent/packages" for base in (root, Path.home().resolve())):
        try:
            for name, source in enabled_extensions(directory).items():
                if configured(config, package_id(name)):
                    sources[directory, name] = source
        except (PackageError, OSError):
            diagnostics.append(_diagnostic("warning", directory, "无法读取扩展包索引，已跳过"))
    for key in tuple(sources):
        if sum(name == key[1] for _, name in sources) > 1:
            diagnostics.append(_diagnostic("warning", key[0], f"重复插件 ID：{package_id(key[1])}"))
            for duplicate in tuple(sources):
                if duplicate[1] == key[1]:
                    del sources[duplicate]
    return sources, tuple(diagnostics)


def _package_matches(runtime: ExtensionRuntime, entries: tuple[PackageEntry, ...]) -> bool:
    return runtime.path is not None and any(
        runtime.path.is_relative_to(spec.directory) and runtime.fingerprint == bytes.fromhex(spec.fingerprint)
        for spec in entries
    )


def _refresh_packages(
    group: WorkspaceExtensions, sources: dict[tuple[Path, str], tuple[PackageEntry, ...]],
    reserved_commands: tuple[str, ...], *, config: Config, activate: bool,
) -> tuple[ExtensionDiagnostic, ...]:
    diagnostics = []
    for key, entries in sources.items():
        if not project_trust(group.local.root, config)[0]:
            break
        previous = group.packages.get(key)
        keep_previous = previous is not None and _package_matches(previous, entries)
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
            candidate = ExtensionRuntime(root=group.local.root, fingerprint=digest.digest(), package_key=key)
            problems = register_entry(candidate, entry, (*reserved_commands, *other_commands),
                                       activate=activate, source=source)
            if not project_trust(group.local.root, config)[0]:
                diagnostics.extend(problems)
                diagnostics.extend(candidate.cleanup())
                return tuple(diagnostics)
            try:
                current = enabled_extensions(key[0]).get(key[1], ())
            except (PackageError, OSError):
                current = ()
            if current != entries:
                diagnostics.extend(problems)
                diagnostics.extend(candidate.cleanup())
                diagnostics.append(candidate._warning("扩展包启用记录已变化，已跳过"))
                if previous is not None and not _package_matches(previous, current):
                    diagnostics.extend(group.packages.pop(key).cleanup())
                break
            if problems:
                diagnostics.extend(problems)
                continue
            if previous is not None:
                diagnostics.extend(previous.cleanup())
            group.packages[key] = candidate
            diagnostics.append(_diagnostic("info", entry, f"已注册扩展包 {key[1]}"))
            if index > 0:
                diagnostics.append(candidate._warning("扩展包活动版本加载失败，已回退到此前启用的版本"))
            break
        else:
            if keep_previous:
                diagnostics.append(previous._warning("扩展包重载失败，保留上一份可用实例"))
            elif previous is not None:
                diagnostics.extend(group.packages.pop(key).cleanup())
    return tuple(diagnostics)


def _finalize_extensions(group: WorkspaceExtensions, config: Config) -> tuple[ExtensionDiagnostic, ...]:
    """后续入口和清理回调都可能撤权。每轮至少移除一个失效实例，发布前重新核对。"""
    root = group.local.root
    diagnostics = []
    while group.local.module_name or group.packages or group.plugins:
        if not project_trust(root, config)[0]:
            diagnostics.extend(group.cleanup())
            group.local = ExtensionRuntime(root=root)
            group.packages.clear()
            group.plugins.clear()
            diagnostics.append(_diagnostic("warning", root, "项目扩展授权已失效，已卸载"))
            break
        stale = []
        if group.local.module_name and not configured(config, "project.legacy"):
            stale.append(group.local)
            group.local = ExtensionRuntime(root=root)
        if group.packages:
            sources, problems = _package_sources(root, config)
            diagnostics.extend(problems)
            for key, runtime in tuple(group.packages.items()):
                if not _package_matches(runtime, sources.get(key, ())):
                    stale.append(group.packages.pop(key))
        for key, runtime in tuple(group.plugins.items()):
            if not plugin_current(runtime, config, root):
                stale.append(group.plugins.pop(key))
        if not stale:
            break
        for runtime in sorted(stale, key=lambda r: r.activation_order, reverse=True):
            diagnostics.extend(runtime.cleanup())
            diagnostics.append(runtime._warning("发布前授权失效或配置已变化，已卸载"))
    return tuple(diagnostics)


def refresh_chat_extension(
    group: WorkspaceExtensions, config: Config, *, root: Path,
    reserved_commands: Iterable[str], reload: bool,
) -> tuple[WorkspaceExtensions, tuple[ExtensionDiagnostic, ...]]:
    diagnostics = []
    if group.local.root != root:
        diagnostics.extend(group.cleanup())
        group = WorkspaceExtensions(local=ExtensionRuntime(root=root))
        reload = True
    if reload or group.packages:
        sources, problems = _package_sources(root, config)
        diagnostics.extend(problems)
        for key in reversed(tuple(group.packages)):
            if key not in sources or (not reload and not _package_matches(group.packages[key], sources[key])):
                runtime = group.packages.pop(key)
                diagnostics.extend(runtime.cleanup())
                diagnostics.append(runtime._warning("项目扩展授权已撤销或包已停用，已卸载扩展包"))
    package_commands = tuple(name for runtime in group._runtimes() if runtime is not group.local
                             for name in runtime.commands)
    commands = tuple(reserved_commands)
    group.local, problems = _refresh_project_extension(
        group.local, config, root=root, reserved_commands=(*commands, *package_commands), reload=reload)
    diagnostics.extend(problems)
    if reload:
        try:
            diagnostics.extend(_refresh_packages(group, sources, commands, config=config, activate=True))
        except asyncio.CancelledError:
            group.cleanup()
            raise
        if group.active and not project_trust(root, config)[0]:
            diagnostics.extend(group.cleanup())
            diagnostics.append(_diagnostic("warning", root, "项目扩展授权已失效，已卸载"))
            return WorkspaceExtensions(local=ExtensionRuntime(root=root)), tuple(diagnostics)
        group.packages = {key: group.packages[key] for key in sources if key in group.packages}
    try:
        diagnostics.extend(refresh_plugins(group, config, commands, reload=reload))
    except asyncio.CancelledError:
        group.cleanup()
        raise
    diagnostics.extend(_finalize_extensions(group, config))
    return group, tuple(diagnostics)


def load_workspace_extensions(
    registry: ToolRegistry, config: Config, *, workspace: str | Path | None = None,
    reserved_commands: Iterable[str] = (), activate: bool = False, retain: bool = False,
) -> tuple[WorkspaceExtensions, tuple[ExtensionDiagnostic, ...]]:
    root = project_root(Path(workspace if workspace is not None else config.workspace).resolve())
    group = WorkspaceExtensions(local=ExtensionRuntime(root=root))
    commands = tuple(reserved_commands)
    try:
        diagnostics = load_project_extensions(ToolRegistry(), config, workspace=root, runtime=group.local,
                                              reserved_commands=commands, activate=activate, publish=False)
        sources, problems = _package_sources(root, config)
        diagnostics += problems + _refresh_packages(group, sources, commands, config=config, activate=activate)
        diagnostics += refresh_plugins(group, config, commands, reload=True, activate=activate)
        diagnostics += _finalize_extensions(group, config)
        for runtime in group._runtimes():
            if runtime.module_name is not None:
                diagnostics += runtime.add_tools(registry)
    except BaseException:
        # 取消的候选实例自行释放，这里回收此前已激活的入口和包。
        group.cleanup()
        raise
    if not activate and not retain:
        group.cleanup()
    return group, diagnostics
