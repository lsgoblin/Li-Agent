"""内置插件入口与宿主提供的依赖。静态发现阶段不载入本模块。"""

from functools import partial

from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.registry import Registration
from .policy import WEB_PLUGINS, selected
from .registry import BUILTINS


def tool_entries(workspace_root, *, bash_path, bash_options, bash_fallback_encoding, discovery_tools,
                 skill_catalog, config, delegation, close_callbacks):
    """给每轮注册入口提供依赖，插件筛选和发布顺序仍由宿主管理。"""
    from . import filesystem, memory, search, shell, subagent, todo
    entries = {
        "builtin.filesystem": lambda ctx: filesystem.register(ctx, workspace_root, skill_catalog),
        "builtin.shell": lambda ctx: shell.register(ctx, workspace_root, bash_options, bash_path, bash_fallback_encoding),
    }
    if config is not None:
        from . import web
        for plugin in WEB_PLUGINS:
            entries[plugin] = lambda ctx: web.register(ctx, config, close_callbacks)
        entries["builtin.todo"] = lambda ctx: todo.register(ctx, config)
        entries["builtin.memory"] = lambda ctx: memory.register(ctx, config)
    if discovery_tools:
        entries["builtin.search"] = lambda ctx: search.register(ctx, workspace_root)
    if delegation:
        entries["builtin.subagent"] = subagent.register
    return entries


def discover_resource(config, plugin_id, scan, empty):
    from . import skills, templates

    if not selected(config, plugin_id):
        return empty
    entries = {"builtin.skills": skills.register, "builtin.templates": templates.register}
    descriptor = next(item for item in BUILTINS if item.id == plugin_id)
    providers = []
    register_plugins([(descriptor, partial(entries[plugin_id], scan=scan))],
                     context_factory=lambda d: PluginContext(d, resources=Registration(providers.append)))
    provider, = providers
    return provider(config)


def register_prompts(registry, config, tools):
    from . import memory, plan, review

    entries = {}
    if config.preset == "review" and selected(config, "builtin.review"):
        entries["builtin.review"] = review.register
    if "memory" in tools and selected(config, memory.ID):
        entries[memory.ID] = lambda ctx: memory.prompts(ctx, config)
    if config.plan_mode:
        entries["builtin.plan"] = plan.register
    register_plugins(((d, entries[d.id]) for d in BUILTINS if d.id in entries),
                     context_factory=lambda d: PluginContext(d, prompts=Registration(partial(registry.add, d.id))))
