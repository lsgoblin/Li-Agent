"""在宿主完成授权后加载候选，注册失败时回收实例。"""

import asyncio
import importlib.util
import sys
from collections.abc import Iterable
from pathlib import Path
from uuid import uuid4

from .api import register_plugins
from .diagnostics import ExtensionDiagnostic, diagnostic, timed_entry
from .instance import ExtensionRegistrationError, ExtensionRegistry, ExtensionRuntime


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
    activate: bool, source: bytes, context_factory=None,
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
                             context_factory=lambda _: context_factory(collector, api))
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
