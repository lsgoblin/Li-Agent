"""插件只看到自身声明的配置、资源和能力，不传递完整宿主配置。"""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import logging
from pathlib import Path
from types import MappingProxyType

from .registry import Events, Lifecycle, Registration, Transforms, bind
from .storage import PluginStorage
from .ui import PluginUI
from .types import PluginDescriptor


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


def _secret_strings(value):
    if isinstance(value, str):
        if value:
            # 字典和 %r 会转义引号、换行等字符。
            yield value
            yield repr(value)[1:-1]
            yield ascii(value)[1:-1]
    elif isinstance(value, (int, float, bytes)):
        yield str(value)
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _secret_strings(item)
    elif isinstance(value, Sequence):
        for item in value:
            yield from _secret_strings(item)


def registration_context(runtime, registry, config):
    from ..core.export import redact
    descriptor = runtime.descriptor
    settings = deepcopy(runtime.config_snapshot)
    secrets = tuple(_secret_strings((config.api_key, settings)))

    class Logger(logging.LoggerAdapter):
        def log(self, level, msg, *args, **kwargs):
            if not self.isEnabledFor(level):
                return
            text = logging.LogRecord(self.logger.name, level, "", 0, msg, args, None).getMessage()
            self.logger.log(level, "%s", redact(text, secrets))

    entry = runtime.path
    resources = entry.parent / "resources" if entry.name == "plugin.py" else entry.with_suffix(".resources")
    if "ui" in descriptor.capabilities:
        runtime.ui = PluginUI(descriptor.id, lambda text: redact(text, secrets))
    return PluginContext(descriptor, ui=runtime.ui, **bind(runtime, registry), config=MappingProxyType(settings),
                         logger=Logger(logging.getLogger("coding_agent.plugin." + descriptor.id), {}),
                         storage=PluginStorage(runtime) if "storage" in descriptor.capabilities else None,
                         resources=Resources(resources) if "resources" in descriptor.capabilities else None)
