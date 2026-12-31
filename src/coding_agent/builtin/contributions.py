"""内置贡献只经静态清单和启用策略发布，发现阶段不载入实现。"""

from functools import partial
from types import MappingProxyType

from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.registry import Registration
from .policy import WEB_PLUGINS, selected
from .registry import BUILTINS, PACKAGES
from .inventory import OPERATIONS
from .interfaces import interface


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


def _bind(tool, **policy):
    """Only schema arguments may cross the model/host boundary."""
    from agent_core.tools import ToolResult
    execute = tool.execute
    allowed = set(tool.parameters["properties"])

    if tool.supports_updates:
        allowed.add("on_update")

    async def checked(*args, **kwargs):
        if kwargs.keys() - allowed:
            return ToolResult(False, "工具参数包含未授权字段。")
        return await execute(*args, **kwargs, **policy)

    tool.execute = checked
    return tool


def register_tools(publish, workspace_root, *, bash_path, bash_options, bash_fallback_encoding, discovery_tools,
                   skill_catalog, config, delegation, close_callbacks, scoped):
    entries = {}
    for key, item in PACKAGES.items():
        grant = OPERATIONS.get(key)
        if config is None and grant not in ("files", "shell", "search"):
            continue
        if grant == "delegate" and not delegation:
            continue
        if grant == "search" and not discovery_tools:
            continue
        if item.manifest.tools:
            entries[key] = None

    def inputs(descriptor):
        from ..plugin_runtime.storage import session_operation
        owner = descriptor.id
        grant = OPERATIONS.get(owner)
        mode = config.effective_permissions if config else "default"
        if grant in ("files", "search"):
            return dict(workspace=workspace_root, catalog=skill_catalog,
                        bind=partial(_bind, full_access=mode == "full-access" and not scoped))
        if grant == "shell":
            from ..core.export import known_keys
            return dict(workspace=workspace_root, options=bash_options, path=bash_path, encoding=bash_fallback_encoding,
                        bind=partial(_bind, _output_keys=known_keys(config), permissions=mode, project_only=scoped,
                                     approval_policy=config.approval_policy if config else "ask"))
        if grant == "project":
            return {"tool": interface(descriptor.id).operations(config)["tool"]}
        if owner in WEB_PLUGINS:
            from ..plugin_runtime.network import Network
            return {"network": Network(config, owner), "on_close": close_callbacks.append}
        item = PACKAGES.get(owner)
        if item and item.manifest.session_key:
            return {"session": session_operation(config, owner, item.manifest.session_key)}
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
    from . import coding

    entries = {}
    if include_coding:
        writable = bool({"edit", "write", "bash"}.intersection(tools))
        entries["builtin.coding"] = partial(coding.register, writable=writable, delegated=delegated)
    if config is not None:
        for key, item in PACKAGES.items():
            if "prompts" in item.descriptor.capabilities:
                if item.manifest.tools and not set(item.manifest.tools).intersection(tools):
                    continue
                entries[key] = None

    def options(descriptor):
        if OPERATIONS.get(descriptor.id) == "project":
            return {"prompt": interface(descriptor.id).operations(config)["prompt"]}
        return {"plan_mode": config.plan_mode, "preset": config.preset} if config else {}

    contribute(config, "prompts", entries, registry.add, inputs=options)
