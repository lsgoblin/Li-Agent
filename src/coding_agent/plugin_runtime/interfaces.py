from coding_agent.plugin_runtime.inventory import PACKAGES


def interface(owner):
    """Resolve a trusted stateless interface. Execution authority stays with the caller."""
    from coding_agent.plugin_runtime import PluginContext, register_plugins
    from coding_agent.plugin_runtime.registry import Registration

    item = PACKAGES.get(owner)
    if item is None or "resources" not in item.descriptor.capabilities:
        raise ValueError(f"插件接口不可用：{owner}")
    values = []
    register_plugins([(item.descriptor, item.load())], context_factory=lambda descriptor:
                     PluginContext(descriptor, resources=Registration(values.append)))
    item.check()
    value, = values
    return value



def dependency(owner, name):
    from coding_agent.plugin_runtime.inventory import INTERFACES

    if (owner not in PACKAGES or name not in PACKAGES[owner].manifest.requires
            or name not in INTERFACES):
        raise ValueError(f"插件依赖不可用：{owner} → {name}")
    return interface(INTERFACES[name])
