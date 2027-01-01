"""Application composition. File profiles select names; only host code supplies implementations."""

from dataclasses import replace

from coding_agent.plugin_runtime.inventory import PACKAGES
from coding_agent.plugin_runtime.providers import ContextProvider, ModelAdapter
from coding_agent.plugin_runtime.services import installed_services, resolve
from coding_agent.plugin_runtime.profile import HarnessProfile


def plan(config, *roots):
    return profile_plan(getattr(config, "harness", HarnessProfile()), *roots,
                        disabled=getattr(config, "disabled_plugins", ()))


def profile_plan(profile, *roots, disabled=()):
    profile.check_mounts(PACKAGES)
    candidates = [p for k, p in PACKAGES.items() if profile.includes(k) and k not in disabled]
    choices = {"loop": "builtin.loop.default", "session_store": "builtin.session.disk"}
    choices.update(profile.bindings)
    providers = tuple(p for p in profile.providers if p.plugin_id not in disabled)
    selected = HarnessProfile(name=profile.name, providers=providers, bindings=tuple(choices.items()))
    resolved = resolve(selected, installed_services(candidates), *roots)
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


def branch_summarizer(config, provider):
    """Preserve v1 context wrappers and callable-only summary factories."""
    async def summarize(*args, **kwargs):
        handler = getattr(provider.create, "summarize_branch", None)
        if handler is None:
            # Legacy factories only build the per-turn view. Resolve the default
            # branch operation on demand, within the current mounts and grants.
            key = "context.summary"
            bindings = {**dict(config.harness.bindings), key: "builtin.context.summary"}
            profile = replace(config.harness, bindings=tuple(bindings.items()), providers=())
            factory = profile_plan(profile, key, disabled=config.disabled_plugins).static()[key]
            handler = factory.summarize_branch
        return await handler(*args, **kwargs)

    return provider.summarize_branch(summarize)


def open_store(config, supplied=None, *, temporary=False):
    # Explicit handles belong to the caller. A temporary session may never fall back to disk.
    if supplied is not None:
        return supplied
    if temporary:
        profile = getattr(config, "harness", HarnessProfile())
        bindings = {**dict(profile.bindings), "session_store": "builtin.session.memory"}
        memory = replace(profile, bindings=tuple(bindings.items()))
        factory = profile_plan(memory, "session_store", disabled=getattr(config, "disabled_plugins", ())).static()["session_store"]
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
