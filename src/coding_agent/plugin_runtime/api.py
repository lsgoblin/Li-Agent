"""调用宿主已授权并取得的入口。此层不发现、导入或授权插件。"""

import inspect
from collections.abc import Callable, Iterable

from .context import PluginContext
from .types import PluginDescriptor

type PluginEntry = Callable[[PluginContext], None]


def register_plugins(entries: Iterable[tuple[PluginDescriptor, PluginEntry]], *,
                     context_factory=PluginContext) -> None:
    """先检查整批 ID 和同步 register(ctx) 签名，再按给定顺序调用。"""
    pending = []
    seen = set()
    for descriptor, register in entries:
        if not isinstance(descriptor, PluginDescriptor):
            raise ValueError("注册入口缺少插件描述")
        if descriptor.id in seen:
            raise ValueError(f"重复插件 ID：{descriptor.id}")
        seen.add(descriptor.id)
        ctx = context_factory(descriptor)
        if inspect.isclass(register) or any(
            inspect.iscoroutinefunction(fn) or inspect.isasyncgenfunction(fn) or inspect.isgeneratorfunction(fn)
            for fn in (register, getattr(register, "__call__", None))
        ):
            raise TypeError("插件入口必须是同步 register(ctx)")
        try:
            inspect.signature(register).bind(ctx)
        except (ValueError, TypeError) as exc:
            raise TypeError("插件入口必须接受 register(ctx)") from exc
        pending.append((register, ctx))
    for register, ctx in pending:
        result = register(ctx)
        if result is not None:
            if inspect.iscoroutine(result) or inspect.isgenerator(result):
                result.close()
            raise TypeError("插件 register(ctx) 必须同步返回 None")
