"""Stage one capability at a time. Close registration before publishing callbacks."""

from functools import partial
from types import MappingProxyType

from .api import register_plugins
from .context import PluginContext
from .registry import Registration


def publish_batch(candidates, capability, publish, inputs):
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
        for candidate in candidates:
            descriptor = candidate.descriptor
            if capability not in descriptor.capabilities:
                raise ValueError(f"{descriptor.id} 未声明 {capability}")
            checked.append(candidate)
            yield descriptor, candidate.load()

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
