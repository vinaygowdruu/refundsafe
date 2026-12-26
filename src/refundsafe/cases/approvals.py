"""Approval of large refunds. The caller commits."""

from datetime import datetime

from sqlalchemy import Connection, text

from refundsafe.cases.people import (
    NotAllowed,
    actor_name,
    check_person,
    check_reason,
    has_worked_on,
)
from refundsafe.cases.states import State
from refundsafe.cases.store import move_case

__all__ = ["NotAllowed", "decide_approval"]


def decide_approval(
    conn: Connection, case_id: int, user_id: int, *, approved: bool, reason: str, now: datetime
) -> None:
    reason = check_reason(reason)
    state = conn.execute(
        text("SELECT state FROM cases WHERE id = :id FOR UPDATE"), {"id": case_id}
    ).scalar_one()
    check_person(conn, user_id, case_id, role="APPROVER", who="an approver")
    if state != State.AWAITING_APPROVAL:
        raise NotAllowed("The case is not waiting for approval")
    if has_worked_on(conn, user_id, case_id):
        raise NotAllowed("This person has already worked on the case")
    conn.execute(
        text(
            "INSERT INTO approvals (case_id, approver_id, decision, reason, decided_at)"
            " VALUES (:case_id, :user_id, :decision, :reason, :now)"
        ),
        {
            "case_id": case_id,
            "user_id": user_id,
            "decision": "APPROVED" if approved else "DECLINED",
            "reason": reason,
            "now": now,
        },
    )
    move_case(
        conn,
        case_id,
        State.READY if approved else State.MANUAL_REVIEW,
        actor=actor_name(user_id),
        reason=f"{'Approved' if approved else 'Declined'}: {reason}",
        rule_id="APPROVAL",
        now=now,
    )
