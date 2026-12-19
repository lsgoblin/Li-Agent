"""与旧扩展共享候选实例、模块和生命周期。"""

from copy import deepcopy
import hashlib

from .context import declared_config, same_config
from .discovery import discover, selected
from .permissions import authorized, audit


def plugin_current(runtime, config, root):
    descriptor = runtime.descriptor
    if not selected(config, descriptor.id) or not authorized(descriptor, config, root):
        return False
    try:
        return same_config(runtime.config_snapshot, declared_config(descriptor, config))
    except (OSError, ValueError, RuntimeError):
        return False


def refresh_plugins(group, config, reserved, *, reload, activate=True):
    from ..core.extensions import ExtensionRuntime, _diagnostic, _register_entry
    root = group.local.root
    diagnostics = []
    candidates = {}
    if reload:
        candidates, issues = discover(root, config, group.packages)
        diagnostics.extend(_diagnostic("warning", path, message) for path, message in issues)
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
            diagnostics.append(_diagnostic("warning", item.entry, f"插件 {key} 未授权"))
            continue
        digest = hashlib.sha256(item.source).digest()
        if previous and previous.descriptor == desc and previous.fingerprint == digest:
            continue
        try:
            settings = declared_config(desc, config)
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.append(_diagnostic("warning", item.entry, f"插件 {key} 配置无效：{exc}"))
            continue
        runtime = ExtensionRuntime(root=root, fingerprint=digest, descriptor=desc,
                                   config_snapshot=deepcopy(settings))
        others = tuple(name for r in group._runtimes() if r is not previous for name in r.commands)
        problems = _register_entry(runtime, item.entry, (*reserved, *others), activate=activate, source=item.source, config=config)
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
        diagnostics.append(_diagnostic("info", item.entry, f"已加载 {desc.source.value}:{key} {desc.version}"))
    return tuple(diagnostics)
