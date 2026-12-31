"""Host-selected services. Data only: reading a profile never imports a provider."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# A CLI invocation owns its override. A project and its .env cannot select Python entry points.
requested_profile: ContextVar[str | None] = ContextVar("requested_profile", default=None)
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

    def __post_init__(self):
        _identifier(self.name)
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


def read_profile(name: str | None) -> HarnessProfile:
    """Only a user-owned file selects built-ins. No dynamic module paths or credentials."""
    if name is None:
        return HarnessProfile()
    _identifier(name)
    path = Path.home() / ".coding-agent" / "profiles.toml"
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise ValueError("启动组合文件缺失或路径发生重定向")
        with path.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("组合文件过大")
        data = tomllib.loads(raw.decode("utf-8"))["profile"][name]
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"无法读取启动组合 {name}，请检查用户目录中的 profiles.toml") from exc
    allowed = {"entry", "loop", "session_store", "tools", "context", "preset", "models"}
    if not isinstance(data, dict) or data.keys() - allowed:
        raise ValueError("启动组合字段无效")
    models = data.get("models", {})
    if not isinstance(models, dict) or "preset" in data and not isinstance(data["preset"], str):
        raise ValueError("组合的 models 或 preset 无效")
    if models.keys() - {"openai", "responses", "anthropic", "gemini"}:
        raise ValueError("组合含有未知模型协议")
    choices = [(k, v) for k, v in data.items() if k not in {"models", "preset"}]
    choices.extend(("model." + _identifier(k), v) for k, v in models.items())
    if not all(_identifier(v).startswith("builtin.") for _, v in choices):
        raise ValueError("用户组合只能选择内置服务")
    return HarnessProfile(name=name, bindings=tuple(choices), preset=data.get("preset"))
