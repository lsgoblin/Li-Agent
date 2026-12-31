"""Resolve trusted service factories before activation; never publish a partial graph."""

from collections.abc import Iterable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from inspect import isawaitable, iscoroutine
from types import MappingProxyType
from typing import Any

from ..profile import HarnessProfile, Service


@dataclass(frozen=True, slots=True)
class ServicePlan:
    ordered: tuple[Service, ...]
    roots: tuple[str, ...]

    @property
    def sources(self) -> dict[str, str]:
        return {p.name: p.plugin_id for p in self.ordered}

    def _create(self, spec: Service, values: dict):
        dependencies = {k: values[k] for k in (*spec.requires, *spec.optional) if k in values}
        value = spec.create(MappingProxyType(dependencies))
        if value is None or isawaitable(value):
            if iscoroutine(value):
                value.close()
            raise ValueError(f"服务未返回实现：{spec.plugin_id} → {spec.name}")
        return value

    def static(self) -> Mapping[str, Any]:
        """Obtain stateless factories, never a callback owned by an active turn."""
        if any(p.scope != "application" for p in self.ordered):
            raise ValueError("临时服务需要在轮次内激活")
        values = {}
        for spec in self.ordered:
            values[spec.name] = self._create(spec, values)
        return MappingProxyType({k: values[k] for k in self.roots})

    @asynccontextmanager
    async def open(self, *, activate=True):
        values, published = {}, {}
        async with AsyncExitStack() as stack:
            for spec in self.ordered:
                value = self._create(spec, values)
                if activate and spec.activate is not None:
                    resource = spec.activate(value)
                    # 任何已启动的资源都不能吞掉后续注册的异常或宿主取消。
                    exit_resource = resource.__aexit__
                    await resource.__aenter__()
                    stack.push_async_exit(_cleanup(exit_resource))
                values[spec.name] = value
            published.update((k, values[k]) for k in self.roots)
            try:
                yield MappingProxyType(published)
            finally:
                published.clear()


def _cleanup(exit_resource):
    async def release(*exc):
        await exit_resource(*exc)
    return release


def resolve(profile: HarnessProfile, builtins: Iterable[Service], *roots: str) -> ServicePlan:
    """Version 1 consumers. Dependency order is deterministic, including optional edges."""
    choices = dict(profile.bindings)
    catalog = {}
    for spec in builtins:
        group = catalog.setdefault(spec.name, {})
        if spec.plugin_id in group:
            raise ValueError(f"重复的内置服务：{spec.plugin_id} → {spec.name}")
        group[spec.plugin_id] = spec
    for spec in profile.providers:
        if spec.plugin_id.split(".")[0] in {"builtin", "project", "user", "package"}:
            raise ValueError("自定义服务不能冒用保留来源")
        group = catalog.setdefault(spec.name, {})
        if spec.plugin_id in group:
            raise ValueError(f"重复的服务实现：{spec.plugin_id} → {spec.name}")
        group[spec.plugin_id] = spec

    ordered, visiting = {}, []

    def visit(name, *, optional=False, owner=None):
        path = " → ".join((*visiting, name))
        if name in visiting:
            raise ValueError("循环服务依赖：" + path)
        group = catalog.get(name, {})
        selected = choices.get(name)
        if not group and optional and selected is None:
            return
        if selected is None and len(group) == 1:
            selected = next(iter(group))
        if selected not in group:
            reason = "服务选择不唯一" if group and selected is None else "服务不可用"
            raise ValueError(f"{reason}：{path}（{selected or '-'}），候选 {', '.join(group) or '-'}")
        spec = group[selected]
        if spec.version != 1:
            raise ValueError(f"服务版本不兼容：{path}，需要 1，实际 {spec.version}")
        if owner is not None and owner.scope == "application" and spec.scope == "turn":
            raise ValueError("常驻服务不能引用轮次实例：" + path)
        if name in ordered:
            return
        visiting.append(name)
        for key in spec.requires:
            visit(key, owner=spec)
        for key in spec.optional:
            visit(key, optional=True, owner=spec)
        visiting.pop()
        ordered[name] = spec

    for name in roots:
        visit(name)
    return ServicePlan(tuple(ordered.values()), roots)
