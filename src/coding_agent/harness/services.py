"""Application composition. File profiles select names; only host code supplies implementations."""

from dataclasses import replace

from ..builtin.inventory import PACKAGES
from ..builtin.providers import ContextProvider, ModelAdapter
from ..plugin_runtime.services import installed_services, resolve
from ..profile import HarnessProfile


def plan(config, *roots):
    return profile_plan(getattr(config, "harness", HarnessProfile()), *roots)


def profile_plan(profile, *roots):
    choices = {"loop": "builtin.loop.default", "session_store": "builtin.session.disk"}
    choices.update(profile.bindings)
    selected = replace(profile, bindings=tuple(choices.items()))
    resolved = resolve(selected, installed_services(PACKAGES.values()), *roots)
    for spec in resolved.ordered:
        if spec.scope == "turn" and (spec.name.startswith("model.") or spec.name in {"session_store", "context"}):
            raise ValueError(f"服务需要可在轮次外校验的应用级工厂：{spec.name}")
    return resolved


def turn_plan(config):
    return plan(config, "tools", "context", "loop", "model." + config.protocol)


def _service(config, name, services):
    if services is None:
        services = plan(config, name).static()
    return services[name]


def model_adapter(config, protocol=None, *, services=None) -> ModelAdapter:
    return _service(config, "model." + (protocol or config.protocol), services)


def context_provider(config, *, services=None) -> ContextProvider:
    return _service(config, "context", services)


def open_store(config, supplied=None, *, temporary=False):
    # Explicit handles belong to the caller. A temporary session may never fall back to disk.
    if supplied is not None:
        return supplied
    if temporary:
        memory = HarnessProfile(bindings=(("session_store", "builtin.session.memory"),))
        factory = profile_plan(memory, "session_store").static()["session_store"]
    else:
        factory = plan(config, "session_store").static()["session_store"]
    if not callable(factory):
        raise ValueError("会话存储工厂无效")
    store = factory(config.session_dir)
    if not all(callable(getattr(store, key, None)) for key in (
        "claim", "snapshot", "new_session", "begin_tools", "append_step", "security_transaction",
    )):
        raise ValueError("会话存储缺少受控操作")
    return store
