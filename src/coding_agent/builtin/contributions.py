"""内置贡献只经静态清单和启用策略发布，发现阶段不载入实现。"""

from functools import partial
from types import MappingProxyType

from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.registry import Registration
from .policy import WEB_PLUGINS, selected
from .registry import BUILTINS, PACKAGES


def contribute(config, capability, entries, publish, *, inputs=None):
    """统一筛选、验证和注册；发布者得到宿主核定的来源，插件不能自报 ID。"""
    staged = []
    open_batch = True

    def record(owner, *args, **kwargs):
        if not open_batch:
            raise PermissionError("注册批次已结束")
        staged.append((owner, args, kwargs))

    def context(descriptor):
        registration = Registration(partial(record, descriptor.id))
        options = inputs(descriptor) if inputs else {}
        return PluginContext(descriptor, config=MappingProxyType(options), **{capability: registration})

    def enabled():
        for descriptor in BUILTINS:
            key = descriptor.id
            if key not in entries or (config is not None and not selected(config, key)):
                continue
            if capability not in descriptor.capabilities:
                raise ValueError(f"{key} 未声明 {capability}")
            entry = entries[key]
            if entry is None:
                candidate = PACKAGES[key]
                entry = candidate.load()
                checked.append(candidate)
            yield descriptor, entry

    checked = []
    try:
        register_plugins(enabled(), context_factory=context)
    finally:
        open_batch = False
    for candidate in checked:
        candidate.check()
        key = candidate.descriptor.id
        actual = [args[0] for owner, args, _ in staged if owner == key]
        if capability == "tools" and tuple(t.name for t in actual) != candidate.manifest.tools:
            raise ValueError(f"{key} 注册工具与清单不符")
        if capability == "commands" and tuple("/" + name for name in actual) != candidate.manifest.commands:
            raise ValueError(f"{key} 注册命令与清单不符")
    for owner, args, kwargs in staged:
        publish(owner, *args, **kwargs)


def register_tools(publish, workspace_root, *, bash_path, bash_options, bash_fallback_encoding, discovery_tools,
                   skill_catalog, config, delegation, close_callbacks):
    from . import filesystem, memory, search, shell, subagent

    entries = {
        "builtin.filesystem": lambda ctx: filesystem.register(ctx, workspace_root, skill_catalog),
        "builtin.shell": lambda ctx: shell.register(ctx, workspace_root, bash_options, bash_path, bash_fallback_encoding),
    }
    if config is not None:
        from . import web
        for plugin in WEB_PLUGINS:
            entries[plugin] = lambda ctx: web.register(ctx, config, close_callbacks)
        for key, candidate in PACKAGES.items():
            if candidate.manifest.tools:
                entries[key] = None
        entries["builtin.memory"] = lambda ctx: memory.register(ctx, config)
    if discovery_tools:
        entries["builtin.search"] = lambda ctx: search.register(ctx, workspace_root)
    if delegation:
        entries["builtin.subagent"] = subagent.register

    def inputs(descriptor):
        from ..plugin_runtime.storage import session_operation
        if item := PACKAGES.get(descriptor.id):
            key = item.manifest.session_key
            if key:
                return {"session": session_operation(config, descriptor.id, key)}
        return {}

    contribute(config, "tools", entries, publish, inputs=inputs)


def discover_resource(config, plugin_id, scan, empty):
    providers = []

    def register(ctx):
        ctx.resources.register(scan)

    contribute(config, "resources", {plugin_id: register}, lambda owner, provider: providers.append(provider))
    if not providers:
        return empty
    provider, = providers
    return provider(config)


def register_prompts(registry, config, tools, *, include_coding=True, delegated=False):
    from . import coding, memory

    entries = {}
    if include_coding:
        writable = bool({"edit", "write", "bash"}.intersection(tools))
        entries["builtin.coding"] = partial(coding.register, writable=writable, delegated=delegated)
    if config is not None:
        for key, item in PACKAGES.items():
            if "prompts" in item.descriptor.capabilities:
                entries[key] = None
        if "memory" in tools:
            entries[memory.ID] = lambda ctx: memory.prompts(ctx, config)
    contribute(config, "prompts", entries, registry.add,
               inputs=lambda _: {"plan_mode": config.plan_mode, "preset": config.preset} if config else {})
