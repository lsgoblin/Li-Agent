from dataclasses import replace

import pytest

from coding_agent.plugins.agents.api import Member, Result, reconcile, validate_items


M, R, D = MEMBERS = tuple(Member("g", name, f"child-{name}", f"call-{name}", 3)
                         for name in ("map", "risk", "docs"))


def result(member, status="done"):
    return Result(member, status, member.child_session_id + "#2")


def test_order_capacity_and_idempotence():
    assert reconcile(MEMBERS).start == (M, R)
    assert not reconcile(MEMBERS, active=(M, R)).start
    assert reconcile(MEMBERS, [result(R)], active=(M,)).start == (D,)
    assert not reconcile(MEMBERS, limit=0).start
    plan = reconcile(MEMBERS, [result(R), result(D), result(R), result(M)])
    assert plan.status == "succeeded" and not plan.start and not plan.stop
    assert tuple(r.member for r in plan.results) == MEMBERS
    assert reconcile(MEMBERS, active=(M, R), cancel=(M,)).stop == (M,)
    assert reconcile(MEMBERS, active=(M, R), cancel_all=True).stop == MEMBERS
    assert reconcile(MEMBERS, [result(R)], active=(M,), cancel=(D,)).stop == (D,)


@pytest.mark.parametrize(("states", "expected"), [
    (("done", "timed_out", "cancelled"), "partial"),
    (("failed", "timed_out", "cancelled"), "failed"),
    (("cancelled",) * 3, "cancelled"),
])
def test_terminal_precedence(states, expected):
    results = [result(m, state) for m, state in zip(MEMBERS, states)]
    assert reconcile(MEMBERS, results).status == expected
    assert reconcile(MEMBERS, results, cancel_all=True).status == "cancelled"


@pytest.mark.parametrize("bad", [
    result(replace(R, group_id="another")), result(replace(R, turn=2)), result(replace(R, step=2)),
    result(replace(R, call_id=M.call_id)), result(R, "failed"), result(R, "blocked"),
    replace(result(R), evidence=M.child_session_id + "#2"), replace(result(R), evidence=R.child_session_id + "#3"),
])
def test_conflict_stops_dispatch(bad):
    for cancelled in (False, True):
        plan = reconcile(MEMBERS, [result(R), bad], cancel_all=cancelled)
        assert plan.status == "blocked" and not plan.start


@pytest.mark.parametrize("items", [None, [], [{}], [dict(item_id="a", role="review", task=" ")],
                                   [dict(item_id="a", role="review", task="ok")] * 2,
                                   [dict(item_id="a", role="review", task="ok", child_session_id="old")]])
def test_invalid_members(items):
    with pytest.raises(ValueError):
        validate_items(items)
