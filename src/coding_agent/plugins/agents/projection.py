"""Present a group from the host's verified child bindings without reopening any session."""

from .rules import Member, Result, reconcile


def members(group):
    return tuple(Member(group["group_id"], item["item_id"], item["child_session_id"],
                               item["call_id"], group["step"]) for item in group["items"])


def group_view(group, members, delivered, inspect_member, redact, hide_content, *, active, final):
    rows, results = [], []
    for m, item in zip(members, group["items"]):
        row = dict(item_id=m.item_id, child_session_id=m.child_session_id, call_id=m.call_id,
                   turn=m.turn, role=item["profile"]["role"], model=redact(item["profile"]["model"]),
                   status="queued", stop_reason=None, elapsed_ms=None, evidence=None, body=None)
        try:
            link = inspect_member(m, item)
            if saved := link.get("result"):
                row.update(saved)
                if not delivered:
                    row.update(hide_content(saved))
                results.append(Result(m, saved["status"], saved["evidence"]))
            elif active and m in active.running:
                row["status"] = "running"
            elif not active:
                row["status"] = "blocked"
        except (OSError, ValueError, RuntimeError):
            row.update(status="blocked", stop_reason="unverified")
        rows.append(row)
    decision = reconcile(members, results, cancel_all=bool(group.get("reason")))
    status = decision.status
    if any(r["status"] == "blocked" for r in rows) or not (delivered or active or final):
        status = "blocked"
    elif active and not delivered:
        status = "running"
    return {"group_id": group["group_id"], "step": group["step"], "status": status, "items": rows,
            "reason": group.get("reason"), "delivered": delivered}
