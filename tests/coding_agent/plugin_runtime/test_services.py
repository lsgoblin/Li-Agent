"""服务选择必须在执行入口可见前完成，资源按所有权回收。"""

import asyncio
from contextlib import asynccontextmanager

import pytest

from coding_agent.plugin_runtime.services import resolve
from coding_agent.plugin_runtime.profile import HarnessProfile, Service


def spec(name, *requires, **kw):
    return Service("host." + name, name, lambda deps: tuple(deps), requires=requires, **kw)


def test_only_declared_reachable_dependencies_and_roots_are_visible():
    def bind(deps):
        assert dict(deps) == {"a": (), "b": ("a",)}
        with pytest.raises(TypeError):
            deps["x"] = "bad"
        return 1

    profile = HarnessProfile(providers=(
        spec("unused", "absent"), spec("a"), spec("b", "a"),
        Service("host.c", "c", bind, requires=("a",), optional=("b", "d"))))
    plan = resolve(profile, (), "c")
    assert list(plan.sources.items()) == [("a", "host.a"), ("b", "host.b"), ("c", "host.c")]
    result = plan.static()
    assert result == {"c": 1}
    with pytest.raises(TypeError):
        result["c"] = 0


@pytest.mark.parametrize("providers,diagnostic", [
    ((spec("a", "b"),), "a → b"),
    ((spec("a", "b"), spec("b", optional=("a",))), "a → b → a"),
    ((spec("a", optional=("b",)), spec("b", version=2)), "版本不兼容"),
    ((spec("a", "b"), spec("b", scope="turn")), "常驻服务"),
    ((spec("a"), spec("a")), "重复"),
    ((spec("a"), Service("other.a", "a", str)), "不唯一"),
    ((Service("builtin.fake", "a", str),), "保留来源"),
])
def test_resolution_failures(providers, diagnostic):
    with pytest.raises(ValueError, match=diagnostic):
        resolve(HarnessProfile(providers=providers), (), "a")


def test_explicit_selection_does_not_fall_back_or_execute_candidates():
    bad = Service("alt", "a", lambda _: pytest.fail("unselected"))
    assert resolve(HarnessProfile(bindings=(("a", "host.a"),)), (bad, spec("a")), "a").static() == {"a": ()}
    with pytest.raises(ValueError, match="missing"):
        resolve(HarnessProfile(bindings=(("a", "missing"),)), (bad,), "a")
    with pytest.raises(ValueError, match="missing"):
        resolve(HarnessProfile(bindings=(("b", "missing"),)), (spec("a", optional=("b",)),), "a")


def test_bad_factory_not_published():
    async def asynchronous(deps):
        return "bad"

    for factory in (asynchronous, lambda _: None):
        with pytest.raises(ValueError, match="未返回"):
            resolve(HarnessProfile(), (Service("host.bad", "a", factory),), "a").static()
    with pytest.raises(ValueError, match="重复"):
        HarnessProfile(bindings=(("a", "x"), ("a", "y")))
    with pytest.raises(ValueError, match="无重复"):
        spec("a", "b", optional=("b",))


@pytest.mark.parametrize("failure", ["cancel", "error", "none"])
async def test_rollback_never_swallows_activation_errors_or_cancellation(failure):
    log = []
    starting = asyncio.Event()

    @asynccontextmanager
    async def lifetime(value):
        if value == "b":
            starting.set()
            if failure == "cancel":
                await asyncio.Event().wait()
            if failure == "error":
                raise RuntimeError("failed")
        log.append("+" + value)
        try:
            yield
        except BaseException:
            # An unrelated dependency may try to suppress errors.
            return
        finally:
            log.append("-" + value)

    plan = resolve(HarnessProfile(), (
        Service("host.a", "a", lambda _: "a", scope="turn", activate=lifetime),
        Service("host.b", "b", lambda _: "b", ("a",), scope="turn", activate=lifetime),
    ), "b")
    with pytest.raises(ValueError, match="轮次"):
        plan.static()
    async with plan.open(activate=False) as preview:
        assert preview["b"] == "b"
    assert not preview and not log
    held = []

    async def use():
        async with plan.open() as result:
            held.append(result)
            assert dict(result) == {"b": "b"}

    task = asyncio.create_task(use())
    await asyncio.wait_for(starting.wait(), 2)
    if failure == "none":
        await task
        assert held == [{}]
        assert log == ["+a", "+b", "-b", "-a"]
    else:
        if failure == "cancel":
            task.cancel()
        with pytest.raises(asyncio.CancelledError if failure == "cancel" else RuntimeError):
            await task
        assert not held
        assert log == ["+a", "-a"]
