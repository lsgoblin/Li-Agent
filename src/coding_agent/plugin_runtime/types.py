"""插件静态描述。来源由宿主确定，描述中没有可执行入口或授权状态。"""

import json
import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType

API_VERSION = 1
_CONFIG_TYPES = {
    "string": (str,), "boolean": (bool,), "integer": (int,), "number": (int, float),
    "array": (list, tuple), "object": (dict,), "null": (type(None),),
}
_NAME = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*")
_VERSION = re.compile(r"[0-9][0-9A-Za-z._+!-]{0,63}")
_RESERVED = frozenset({"core", "host", "li-agent", "li_agent", "coding_agent", "agent_core", "agent_ai"})


class PluginSource(Enum):
    BUILTIN = "builtin"
    USER = "user"
    PROJECT = "project"
    PACKAGE = "package"


def _validate_id(plugin_id: str, source: PluginSource) -> None:
    if not isinstance(plugin_id, str) or len(plugin_id) > 128:
        raise ValueError("插件 ID 必须是长度不超过 128 的字符串")
    parts = plugin_id.split(".")
    if not all(_NAME.fullmatch(part) for part in parts):
        raise ValueError("非法插件 ID")
    if parts[0] in _RESERVED or plugin_id == "builtin":
        raise ValueError("插件 ID 使用了宿主保留名称")
    if (parts[0] == "builtin") != (source is PluginSource.BUILTIN):
        raise ValueError("builtin 命名空间仅供内置插件使用，内置 ID 必须以 builtin. 开头")


def _names(values: object, field: str, pattern: str) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or not all(
        isinstance(value, str) and re.fullmatch(pattern, value) for value in values
    ):
        raise ValueError(f"非法插件 {field} 声明")
    if len(set(values)) != len(values):
        raise ValueError(f"重复的插件 {field} 声明")
    return tuple(values)


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginDescriptor:
    id: str
    source: PluginSource
    version: str
    api_version: int
    author: str = ""
    description: str = ""
    config_keys: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    config_defaults: Mapping = field(default_factory=dict, repr=False, hash=False)
    config_types: Mapping = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.source, PluginSource):
            raise ValueError("插件来源必须由宿主指定")
        _validate_id(self.id, self.source)
        if not isinstance(self.version, str) or not _VERSION.fullmatch(self.version):
            raise ValueError("非法插件版本")
        if type(self.api_version) is not int or self.api_version != API_VERSION:
            raise ValueError("不支持的插件 API 版本")
        if not isinstance(self.author, str) or not isinstance(self.description, str):
            raise ValueError("插件作者和描述必须是字符串")
        object.__setattr__(self, "config_keys", _names(self.config_keys, "config_keys", r"[A-Za-z][A-Za-z0-9_-]*"))
        object.__setattr__(self, "capabilities", _names(
            self.capabilities, "capabilities", r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*"))

        for field_name in ("config_types", "config_defaults"):
            data = getattr(self, field_name)
            if not isinstance(data, Mapping) or not set(data).issubset(self.config_keys):
                raise ValueError(f"{self.id}.{field_name} 只能包含已声明的配置键")
            object.__setattr__(self, field_name, MappingProxyType(deepcopy(dict(data))))
        for key, kind in self.config_types.items():
            if not isinstance(kind, str) or kind not in _CONFIG_TYPES:
                raise ValueError(f"{self.id}.{key} 配置类型无效")
        for key, value in self.config_defaults.items():
            self.validate_config(key, value, "config_defaults")

    def validate_config(self, key, value, source):
        kind = self.config_types.get(key)
        if kind and type(value) not in _CONFIG_TYPES[kind]:
            raise ValueError(f"{source} [{self.id}.{key}] 应为 {kind}")
        try:
            json.dumps(value, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            raise ValueError(f"{source} [{self.id}.{key}] 必须是有效 JSON 值") from None

    @property
    def config_bindings(self) -> tuple[tuple[str, str], ...]:
        """用 (插件 ID, 本地键) 标识配置，避免拼接命名空间。"""
        return tuple((self.id, key) for key in self.config_keys)


def parse_descriptors(
    candidates: Iterable[tuple[PluginSource, Mapping[str, object]]],
) -> tuple[PluginDescriptor, ...]:
    """一次校验全部静态元数据，禁止清单覆盖宿主来源。"""
    descriptors = []
    seen = set()
    for source, metadata in candidates:
        if not isinstance(metadata, Mapping) or "source" in metadata:
            raise ValueError("插件清单必须为映射，不能声明来源")
        try:
            descriptor = PluginDescriptor(source=source, **metadata)
        except TypeError as exc:
            raise ValueError("插件清单缺少必填字段或包含未知字段") from exc
        if descriptor.id in seen:
            raise ValueError(f"重复插件 ID：{descriptor.id}")
        seen.add(descriptor.id)
        descriptors.append(descriptor)
    return tuple(descriptors)
