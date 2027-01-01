"""内置贡献只经静态清单和启用策略发布，发现阶段不载入实现。"""

from functools import partial

from coding_agent.host.catalog import PACKAGES, ordered
from coding_agent.host.policy import WEB_PLUGINS, selected
from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.plugin_runtime.inventory import OPERATIONS


def contribute(config, capability, entries, publish, *, inputs=None):
    """统一筛选、验证和注册；发布者得到宿主核定的来源，插件不能自报 ID。"""
    from coding_agent.plugin_runtime.batch import publish_batch
    candidates = (PACKAGES[d.id] for d in ordered(config)
                  if d.id in entries and (config is None or selected(config, d.id)))
    publish_batch(candidates, capability, publish, inputs)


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
    entries = set()
    for key, item in PACKAGES.items():
        grant = OPERATIONS.get(key)
        if config is None and grant not in ("files", "shell", "search"):
            continue
        if grant == "delegate" and not delegation:
            continue
        if grant == "search" and not discovery_tools:
            continue
        if item.manifest.tools:
            entries.add(key)

    def inputs(descriptor):
        from coding_agent.host.storage import session_operation
        owner = descriptor.id
        grant = OPERATIONS.get(owner)
        mode = config.effective_permissions if config else "default"
        if grant in ("files", "search"):
            return dict(workspace=workspace_root, catalog=skill_catalog,
                        bind=partial(_bind, full_access=mode == "full-access" and not scoped))
        if grant == "shell":
            from coding_agent.host.session.export import known_keys
            return dict(workspace=workspace_root, options=bash_options, path=bash_path, encoding=bash_fallback_encoding,
                        bind=partial(_bind, _output_keys=known_keys(config), permissions=mode, project_only=scoped,
                                     approval_policy=config.approval_policy if config else "ask"))
        if grant == "project":
            return {"tool": interface(descriptor.id).operations(config)["tool"]}
        if owner in WEB_PLUGINS:
            from coding_agent.host.network import Network
            return {"network": Network(config, owner), "on_close": close_callbacks.append}
        item = PACKAGES.get(owner)
        if item and item.manifest.session_key:
            return {"session": session_operation(config, owner, item.manifest.session_key)}
        return {}

    contribute(config, "tools", entries, publish, inputs=inputs)


def register_prompts(registry, config, tools, *, include_role=True, delegated=False, catalog=None):
    entries = set()
    for key, item in PACKAGES.items():
        grant = OPERATIONS.get(key)
        if "prompts" not in item.descriptor.capabilities:
            continue
        if grant == "role" and not include_role:
            continue
        if grant == "catalog" and (catalog is None or "read" not in tools):
            continue
        if config is None and grant not in ("role", "catalog"):
            continue
        if item.manifest.tools and not set(item.manifest.tools).intersection(tools):
            continue
        entries.add(key)

    def options(descriptor):
        grant = OPERATIONS.get(descriptor.id)
        if grant == "role":
            return {"writable": bool({"edit", "write", "bash"}.intersection(tools)), "delegated": delegated}
        if grant == "catalog":
            return {"catalog": catalog}
        if grant == "project":
            return {"prompt": interface(descriptor.id).operations(config)["prompt"]}
        return {"plan_mode": config.plan_mode, "preset": config.preset} if config else {}

    contribute(config, "prompts", entries, registry.add, inputs=options)
