"""The host owns authorization, reserved names, storage and final validation of transformed views."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from copy import deepcopy
from inspect import isawaitable
from types import MappingProxyType
from typing import Any

from coding_agent.host.view import estimate_prompt_tokens, group_messages, should_compact
from coding_agent.plugin_runtime.context import PluginContext, Resources
from coding_agent.plugin_runtime.diagnostics import diagnostic
from coding_agent.plugin_runtime.discovery import discover
from coding_agent.plugin_runtime.instance import ExtensionRuntime as Runtime
from coding_agent.plugin_runtime.loader import register_entry
from coding_agent.plugin_runtime.registry import bind
from coding_agent.plugin_runtime.ui import PluginUI

from .catalog import RESERVED_COMMANDS, RESERVED_TOOLS
from .storage import PluginStorage
from .trust import audit, authorized, declared_config, plugin_current, same_config


class ExtensionRuntime(Runtime):
    tool_names = RESERVED_TOOLS
    command_names = RESERVED_COMMANDS

    async def transform(
        self, messages: list[dict[str, Any]], *, budget: int, tools: list[dict[str, Any]] | None,
        policy=None,
    ) -> list[dict[str, Any]]:
        """只变换请求视图副本；非法、越预算或异常时保留上一份有效视图。"""
        if policy is not None and policy.input_token_budget != budget:
            raise ValueError("扩展变换与请求的输入预算不一致")
        if type(budget) is not int or budget < 1:
            raise ValueError("input_token_budget 必须是正整数。")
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
                over = (await policy.calculate(should_compact, candidate, policy, tools=tools) if policy is not None
                        else estimate_prompt_tokens(candidate, tools=tools) > budget)
                if over:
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


def _secret_strings(value):
    if isinstance(value, str):
        if value:
            # 字典和 %r 会转义引号、换行等字符。
            yield value
            yield repr(value)[1:-1]
            yield ascii(value)[1:-1]
    elif isinstance(value, (int, float, bytes)):
        yield str(value)
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _secret_strings(item)
    elif isinstance(value, Sequence):
        for item in value:
            yield from _secret_strings(item)


def registration_context(runtime, registry, config):
    from coding_agent.host.session.export import redact
    descriptor = runtime.descriptor
    settings = deepcopy(runtime.config_snapshot)
    secrets = tuple(_secret_strings((config.api_key, settings)))

    class Logger(logging.LoggerAdapter):
        def log(self, level, msg, *args, **kwargs):
            if not self.isEnabledFor(level):
                return
            text = logging.LogRecord(self.logger.name, level, "", 0, msg, args, None).getMessage()
            self.logger.log(level, "%s", redact(text, secrets))

    entry = runtime.path
    resources = entry.parent / "resources" if entry.name == "plugin.py" else entry.with_suffix(".resources")
    if "ui" in descriptor.capabilities:
        runtime.ui = PluginUI(descriptor.id, lambda text: redact(text, secrets))
    return PluginContext(descriptor, ui=runtime.ui, **bind(runtime, registry), config=MappingProxyType(settings),
                         logger=Logger(logging.getLogger("coding_agent.plugin." + descriptor.id), {}),
                         storage=PluginStorage(runtime) if "storage" in descriptor.capabilities else None,
                         resources=Resources(resources) if "resources" in descriptor.capabilities else None)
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
        problems = register_entry(runtime, item.entry, (*reserved, *others), activate=activate, source=item.source,
                                  context_factory=lambda instance, api: registration_context(instance, api, config))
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
