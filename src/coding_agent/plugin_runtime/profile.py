"""Host-selected services. Data only: reading a profile never imports a provider."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any

from coding_agent.plugin_runtime.composition import Mount, expand

_NAME = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*")


def _identifier(value):
    if not isinstance(value, str) or len(value) > 128 or not _NAME.fullmatch(value):
        raise ValueError("服务或组合标识无效")
    return value


@dataclass(frozen=True, slots=True)
class Service:
    """A trusted host supplies factories. Only declared dependencies are passed to create."""

    plugin_id: str
    name: str
    create: Callable[[Mapping[str, Any]], Any] = field(repr=False)
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    version: int = 1
    scope: str = "application"
    activate: Callable[[Any], AbstractAsyncContextManager] | None = field(default=None, repr=False)

    def __post_init__(self):
        _identifier(self.plugin_id)
        _identifier(self.name)
        if not isinstance(self.requires, tuple) or not isinstance(self.optional, tuple):
            raise ValueError("服务依赖必须是元组")
        deps = (*self.requires, *self.optional)
        for key in deps:
            _identifier(key)
        if len(set(deps)) != len(deps):
            raise ValueError("服务依赖必须是无重复项的元组")
        if not callable(self.create) or type(self.version) is not int or self.version < 1:
            raise ValueError("服务工厂或版本无效")
        if self.scope not in ("application", "turn") or (
            self.activate is not None and (not callable(self.activate) or self.scope != "turn")
        ):
            raise ValueError("服务作用域无效，激活资源须由轮次持有")


@dataclass(frozen=True, slots=True)
class HarnessProfile:
    """Immutable selection, independent of the business preset and its saved digest."""

    name: str = "default"
    bindings: tuple[tuple[str, str], ...] = ()
    providers: tuple[Service, ...] = field(default=(), repr=False)
    preset: str | None = None
    bundles: tuple[str, ...] | None = None
    mounts: tuple[Mount, ...] = field(default=(), init=False, repr=False)

    def check_mounts(self, installed):
        for item in self.mounts:
            if item.plugin_id not in installed:
                raise ValueError("组合插件不可用：" + " → ".join((*item.paths[0], item.plugin_id)))

    def includes(self, key):
        return self.bundles is None or any(item.plugin_id == key for item in self.mounts)

    def __post_init__(self):
        _identifier(self.name)
        if self.bundles is not None:
            if not isinstance(self.bundles, tuple):
                raise ValueError("组合包必须是名称元组")
            object.__setattr__(self, "mounts", expand(self.bundles))
        if self.preset is not None:
            _identifier(self.preset)
        if not isinstance(self.providers, tuple) or not all(isinstance(item, Service) for item in self.providers):
            raise ValueError("提供者必须是受信宿主提供的服务元组")
        if not isinstance(self.bindings, tuple) or not all(isinstance(b, tuple) and len(b) == 2 for b in self.bindings):
            raise ValueError("服务选择必须是键值对元组")
        for name, plugin_id in self.bindings:
            _identifier(name)
            _identifier(plugin_id)
        if len(dict(self.bindings)) != len(self.bindings):
            raise ValueError("重复的服务选择")

    @property
    def temporary(self):
        return dict(self.bindings).get("session_store") == "builtin.session.memory"
