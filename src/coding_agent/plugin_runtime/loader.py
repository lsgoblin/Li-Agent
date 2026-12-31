"""在宿主完成授权后加载候选，注册失败时回收实例。"""

import asyncio
from collections.abc import Iterable
from copy import deepcopy
import hashlib
import importlib.util
from pathlib import Path
import sys
from uuid import uuid4

from ..config import Config
from .api import register_plugins
from .context import registration_context
from .diagnostics import ExtensionDiagnostic, diagnostic, timed_entry
from .discovery import discover
from .instance import ExtensionRegistrationError, ExtensionRegistry, ExtensionRuntime
from .trust import audit, authorized, declared_config, plugin_current, same_config


def _import(entry: Path, *, source: bytes):
    name = "_coding_agent_project_extension_" + uuid4().hex
    try:
        spec = importlib.util.spec_from_file_location(name, entry)
    except (ValueError, OSError):
        spec = None
    if spec is None or spec.loader is None:
        return None, diagnostic("warning", entry, "无法创建扩展加载器，已跳过")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        exec(compile(source, str(entry), "exec"), module.__dict__)
    except asyncio.CancelledError:
        sys.modules.pop(name, None)
        raise
    except (Exception, SystemExit) as exc:
        sys.modules.pop(name, None)
        return None, diagnostic("warning", entry, f"扩展加载失败：{type(exc).__name__}，已跳过")
    return module, None


@timed_entry
def register_entry(
    collector: ExtensionRuntime, entry: Path, reserved_commands: Iterable[str], *,
    activate: bool, source: bytes, config: Config | None = None,
) -> tuple[ExtensionDiagnostic, ...]:
    collector.path = entry
    try:
        module, error = _import(entry, source=source)
    except asyncio.CancelledError:
        collector.clear()
        raise
    if error is not None:
        collector.clear()
        return (error,)
    collector.module_name = module.__name__
    api = ExtensionRegistry(collector.tools, collector, reserved_commands=reserved_commands)
    try:
        register = getattr(module, "register", None)
        if not callable(register):
            collector.clear()
            return (diagnostic("warning", entry, "扩展缺少 register(registry) 入口，已跳过"),)
        if collector.descriptor is None:
            collector._reject_async(register(api))
        else:
            register_plugins([(collector.descriptor, register)],
                             context_factory=lambda _: registration_context(collector, api, config))
        # Legacy entries may have accessed the old public registry directly.
        if name := collector.conflicts():
            raise ExtensionRegistrationError(f"扩展工具与保留工具重名：{name}")
    except asyncio.CancelledError:
        collector.clear()
        raise
    except ExtensionRegistrationError as exc:
        collector.clear()
        return (diagnostic("warning", entry, f"扩展注册失败：{exc}，已跳过"),)
    except (Exception, SystemExit) as exc:
        collector.clear()
        return (diagnostic("warning", entry, f"扩展注册失败：{type(exc).__name__}，已跳过"),)
    if activate:
        activation_error = collector.activate()
        if activation_error is not None:
            return tuple(collector.diagnostics)
        if name := collector.conflicts():
            collector.cleanup()
            return (collector._warning(f"扩展工具与保留工具重名：{name}"),)
    return ()


def refresh_plugins(group, config, reserved, *, reload, activate=True):
    root = group.local.root
    diagnostics = []
    candidates = {}
    if reload:
        candidates, issues = discover(root, config, group.packages)
        diagnostics.extend(diagnostic("warning", path, message) for path, message in issues)
    for key, previous in list(group.plugins.items()):
        if not plugin_current(previous, config, root) or (reload and key not in candidates):
            diagnostics.extend(group.plugins.pop(key).cleanup())
            diagnostics.append(previous._warning("插件已停用、授权失效或配置已变化"))
    for key, item in candidates.items():
        desc = item.descriptor
        previous = group.plugins.get(key)
        if previous and (previous.descriptor.source != desc.source or previous.path != item.entry
                         or previous.descriptor.config_keys != desc.config_keys
                         or previous.descriptor.config_types != desc.config_types
                         or not same_config(previous.descriptor.config_defaults, desc.config_defaults)):
            diagnostics.extend(group.plugins.pop(key).cleanup())
            previous = None
        if not authorized(desc, config, root):
            if previous:
                diagnostics.extend(group.plugins.pop(key).cleanup())
            diagnostics.append(diagnostic("warning", item.entry, f"插件 {key} 未授权"))
            continue
        digest = hashlib.sha256(item.source).digest()
        if previous and previous.descriptor == desc and previous.fingerprint == digest:
            continue
        try:
            settings = declared_config(desc, config)
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.append(diagnostic("warning", item.entry, f"插件 {key} 配置无效：{exc}"))
            continue
        runtime = ExtensionRuntime(root=root, fingerprint=digest, descriptor=desc,
                                   config_snapshot=deepcopy(settings))
        others = tuple(name for r in group._runtimes() if r is not previous for name in r.commands)
        problems = register_entry(runtime, item.entry, (*reserved, *others), activate=activate, source=item.source, config=config)
        diagnostics.extend(problems)
        audit.info("plugin=%s:%s registered=%s", desc.source.value, key, not problems)
        if not problems and not plugin_current(runtime, config, root):
            diagnostics.extend(runtime.cleanup())
            if previous:
                diagnostics.extend(group.plugins.pop(key).cleanup())
            diagnostics.append(runtime._warning("插件授权失效或配置已变化"))
            continue
        if problems:
            if previous and plugin_current(previous, config, root):
                diagnostics.append(previous._warning("插件重载失败，保留上一份可用实例"))
            elif previous:
                diagnostics.extend(group.plugins.pop(key).cleanup())
            continue
        if previous:
            diagnostics.extend(previous.cleanup())
        group.plugins[key] = runtime
        diagnostics.append(diagnostic("info", item.entry, f"已加载 {desc.source.value}:{key} {desc.version}"))
    return tuple(diagnostics)
