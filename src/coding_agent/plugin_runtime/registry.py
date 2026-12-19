"""把公开注册操作绑定到单个候选实例，校验声明后才允许写入。"""

from dataclasses import dataclass
from typing import Callable

from .hooks import NAMES


@dataclass(frozen=True)
class Registration:
    register: Callable


@dataclass(frozen=True)
class Events:
    on: Callable


@dataclass(frozen=True)
class Lifecycle:
    on_activate: Callable
    on_cleanup: Callable


@dataclass(frozen=True)
class Transforms:
    register_transform: Callable


@dataclass(frozen=True)
class Prompt:
    name: str
    content: str | Callable
    order: int
    requires: tuple[str, ...]


def bind(runtime, registry):
    descriptor = runtime.descriptor

    def allow(capability, fn):
        def register(*args, **kwargs):
            if capability not in descriptor.capabilities:
                raise PermissionError("未声明注册能力")
            return fn(*args, **kwargs)
        return register

    def prompt(name, content, *, order=100, requires=()):
        if (not isinstance(name, str) or not name.strip() or name in runtime.prompts
                or not (callable(content) or isinstance(content, str) and content.strip())
                or type(order) is not int or not isinstance(requires, (list, tuple))
                or not all(isinstance(key, str) for key in requires)):
            raise ValueError("提示段声明无效或重名")
        runtime.prompts[name] = Prompt(name, content, order, tuple(requires))

    def hook(name, callback):
        if not callable(callback) or name not in NAMES | {"before_tool"}:
            raise ValueError("未知决策 Hook 或回调不可调用")
        if name == "before_tool":
            runtime.guards.append(callback)
        else:
            runtime.decisions.setdefault(name, []).append(callback)

    return dict(
        tools=Registration(allow("tools", registry.register)),
        commands=Registration(allow("commands", registry.register_command)),
        prompts=Registration(allow("prompts", prompt)),
        events=Events(allow("events", registry.on_event)),
        hooks=Registration(allow("hooks", hook)),
        lifecycle=Lifecycle(allow("lifecycle", registry.on_activate), allow("lifecycle", registry.on_cleanup)),
        context=Transforms(allow("context", registry.register_context_transform)),
    )
