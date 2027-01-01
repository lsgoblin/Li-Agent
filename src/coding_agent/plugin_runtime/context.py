"""插件只看到自身声明的配置、资源和能力，不传递完整宿主配置。"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from .registry import Events, Lifecycle, Registration, Transforms
from .types import PluginDescriptor
from .ui import PluginUI


class PluginStorage(Protocol):
    async def get(self, scope, key, default=None): ...
    async def set(self, scope, key, value): ...
    async def delete(self, scope, key): ...


@dataclass(frozen=True)
class Resources:
    directory: Path

    def read_text(self, name: str) -> str:
        path = self.directory / name
        if (Path(name).is_absolute() or ".." in Path(name).parts or path.resolve(strict=True) != path
                or not path.is_file()):
            raise ValueError("插件资源越界或不是普通文件")
        with path.open("rb") as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise ValueError("插件资源超过大小限制")
        return data.decode("utf-8")


@dataclass(frozen=True, slots=True)
class PluginContext:
    descriptor: PluginDescriptor
    tools: Registration | None = None
    commands: Registration | None = None
    prompts: Registration | None = None
    events: Events | None = None
    hooks: Registration | None = None
    lifecycle: Lifecycle | None = None
    context: Transforms | None = None
    config: Mapping = field(default_factory=lambda: MappingProxyType({}))
    logger: logging.LoggerAdapter | None = None
    resources: Resources | Registration | None = None
    storage: PluginStorage | None = None
    ui: PluginUI | None = None

    @property
    def capabilities(self):
        return frozenset(self.descriptor.capabilities)
