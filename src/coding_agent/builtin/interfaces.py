from .inventory import PACKAGES


def interface(owner):
    """Resolve a trusted stateless interface. Execution authority stays with the caller."""
    from ..plugin_runtime import PluginContext, register_plugins
    from ..plugin_runtime.registry import Registration

    item = PACKAGES.get(owner)
    if item is None or "resources" not in item.descriptor.capabilities:
        raise ValueError(f"插件接口不可用：{owner}")
    values = []
    register_plugins([(item.descriptor, item.load())], context_factory=lambda descriptor:
                     PluginContext(descriptor, resources=Registration(values.append)))
    item.check()
    value, = values
    return value
