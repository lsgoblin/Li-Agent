"""Resolve only the selected frontend. CLI options stay under host control."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import NamedTuple

from coding_agent.host.services import profile_plan
from coding_agent.plugin_runtime.profile import HarnessProfile


_invocation = ContextVar("frontend", default=None)
_ROUTES = (("chat", ()), ("chat", ("--full-screen",)), ("rpc", ()))


class _Frontend(NamedTuple):
    profile: HarnessProfile
    source: str
    service: object
    route: tuple[str, tuple[str, ...]]


def entry_plan(profile, explicit=None, *, disabled=()):
    bindings = dict(profile.bindings)
    bindings["entry"] = explicit or bindings.get("entry", "builtin.entry.chat")
    return profile_plan(replace(profile, bindings=tuple(bindings.items())), "entry", disabled=disabled)


def _resolve(profile, explicit=None, *, disabled=()):
    plan = entry_plan(profile, explicit, disabled=disabled)
    selected = plan.sources["entry"]
    active = _invocation.get()
    if active and active.profile == profile and active.source == selected:
        plan.check_sources()
        return active
    service = plan.static()["entry"]
    route = getattr(service, "route", None)
    for allowed in _ROUTES:
        if route == allowed:
            return _Frontend(profile, selected, service, allowed)
    raise ValueError("启动组合不能指定其他命令或监听参数")


@contextmanager
def invocation(profile):
    """The nested Typer command reuses the already selected service."""
    active = _resolve(profile)
    token = _invocation.set(active)
    try:
        yield active.route
    finally:
        _invocation.reset(token)


def rpc_entry(profile=None, *, disabled=()):
    return _resolve(profile or HarnessProfile(), "builtin.entry.rpc", disabled=disabled).service


def terminal_entry(full_screen, profile=None, *, disabled=()):
    key = "builtin.entry.fullscreen" if full_screen else "builtin.entry.chat"
    return _resolve(profile or HarnessProfile(), key, disabled=disabled).service
