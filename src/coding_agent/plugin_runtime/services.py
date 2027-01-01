"""Resolve trusted service factories before activation; never publish a partial graph."""

from collections.abc import Callable, Iterable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from inspect import isawaitable, iscoroutine
from types import MappingProxyType
from typing import Any

from coding_agent.plugin_runtime.profile import HarnessProfile, Service
from .api import register_plugins
from .official import Installed
from .registry import Registration
from .types import PluginDescriptor


@dataclass(frozen=True, slots=True)
class _Declaration:
    candidate: Installed
    name: str
    version: int
    requires: tuple[str, ...]
    optional: tuple[str, ...]
    scope: str = "application"

    @property
    def plugin_id(self):
        return self.candidate.descriptor.id


def installed_services(candidates: Iterable[Installed]):
    """Describe installed providers without executing any plugin code."""
    for item in candidates:
        manifest = item.manifest
        for target in manifest.provides:
            name, version = target.split("@")
            yield _Declaration(item, name, int(version),
                               tuple(d.split("@")[0] for d in manifest.requires),
                               tuple(d.split("@")[0] for d in manifest.optional))


@dataclass(frozen=True, slots=True)
class _ServiceContext:
    descriptor: PluginDescriptor
    services: Registration
    verify: Callable[[], None]


def _register(ordered):
    """Only after resolution, register each selected package once into a private table."""
    selected = {d.plugin_id: d.candidate for d in ordered if isinstance(d, _Declaration)}
    if not selected:
        return ordered
    factories = {}
    accepting = True

    def context(descriptor):
        def add(name, create):
            if not accepting or not isinstance(name, str) or (descriptor.id, name) in factories or not callable(create):
                raise ValueError(f"{descriptor.id} 服务重复、无效或已结束注册")
            factories[descriptor.id, name] = create

        return _ServiceContext(descriptor, Registration(add), selected[descriptor.id].check)

    try:
        register_plugins(((item.descriptor, item.load()) for item in selected.values()), context_factory=context)
    finally:
        accepting = False
    for owner, item in selected.items():
        item.check()
        declared = {target.split("@")[0] for target in item.manifest.provides}
        actual = {name for key, name in factories if key == owner}
        if actual != declared:
            raise ValueError(f"{owner} 注册服务与清单不符")
    return tuple(Service(d.plugin_id, d.name, factories[d.plugin_id, d.name], d.requires, d.optional, d.version)
                 if isinstance(d, _Declaration) else d for d in ordered)


@dataclass(frozen=True, slots=True)
class ServicePlan:
    ordered: tuple[Service | _Declaration, ...]
    roots: tuple[str, ...]

    @property
    def sources(self) -> dict[str, str]:
        return {p.name: p.plugin_id for p in self.ordered}

    def check_sources(self):
        for item in self.ordered:
            if isinstance(item, _Declaration):
                item.candidate.check()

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
        for spec in _register(self.ordered):
            values[spec.name] = self._create(spec, values)
        return MappingProxyType({k: values[k] for k in self.roots})

    @asynccontextmanager
    async def open(self, *, activate=True):
        values, published = {}, {}
        async with AsyncExitStack() as stack:
            for spec in _register(self.ordered):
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


def resolve(profile: HarnessProfile, builtins: Iterable[Service | _Declaration], *roots: str) -> ServicePlan:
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
        if isinstance(spec, _Declaration):
            manifest = spec.candidate.manifest
            for dependency in (*manifest.requires, *manifest.optional):
                key, version = dependency.split("@")
                if dependency in manifest.optional and key not in catalog and key not in choices:
                    continue
                if version != "1":
                    raise ValueError(f"服务版本不兼容：{path} → {dependency}")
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
