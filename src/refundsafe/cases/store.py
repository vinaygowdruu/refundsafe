"""Opens and moves cases. Each move and its audit record are saved together."""

import secrets
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, text

from refundsafe.cases.states import MoveRefused, State, check_move
from refundsafe.rules.engine import PaymentKind, RuleSet, deadline

LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O or 1/I/L


@dataclass(frozen=True)
class OpenedCase:
    id: int
    reference: str
    created: bool


def open_case(
    conn: Connection, payment_id: int, rules: RuleSet | None, *, actor: str, now: datetime
) -> OpenedCase:
    """Open the payment's only case, or return the one it already has."""
    payment = conn.execute(
        text("SELECT kind, paid_at FROM payments WHERE id = :id"), {"id": payment_id}
    ).one()
    due = deadline(PaymentKind(payment.kind), payment.paid_at, rules) if rules else None
    row = conn.execute(
        text(
            "INSERT INTO cases (reference, payment_id, deadline, rule_version, opened_at)"
            " VALUES (:reference, :payment_id, :due, :version, :now)"
            " ON CONFLICT (payment_id) DO NOTHING RETURNING id, reference"
        ),
        {
            "reference": "RS-" + "".join(secrets.choice(LETTERS) for _ in range(10)),
            "payment_id": payment_id,
            "due": due,
            "version": rules.version if rules else None,
            "now": now,
        },
    ).one_or_none()
    if row is None:
        row = conn.execute(
            text("SELECT id, reference FROM cases WHERE payment_id = :id"), {"id": payment_id}
        ).one()
        return OpenedCase(row.id, row.reference, created=False)
    _audit(
        conn,
        case_id=row.id,
        actor=actor,
        old=None,
        new=State.OPEN,
        rule_id="DEADLINE" if rules else None,
        version=rules.version if rules else None,
        reason="Case opened",
        now=now,
    )
    return OpenedCase(row.id, row.reference, created=True)


def move_case(
    conn: Connection,
    case_id: int,
    new: State,
    *,
    actor: str,
    reason: str,
    now: datetime,
    rule_id: str | None = None,
) -> None:
    """Move a case, or raise MoveRefused and change nothing. The caller commits."""
    case = conn.execute(
        text("SELECT state, rule_version FROM cases WHERE id = :id FOR UPDATE"), {"id": case_id}
    ).one_or_none()
    if case is None:
        raise LookupError(f"Case {case_id} does not exist")
    old = State(case.state)
    sent = set(
        conn.execute(
            text("SELECT kind FROM movements WHERE case_id = :id"), {"id": case_id}
        ).scalars()
    )
    check_move(old, new, sent)
    if case.rule_version is None and new not in (State.MANUAL_REVIEW, State.REJECTED):
        raise MoveRefused(f"The case has no rules, so it cannot move to {new}")
    conn.execute(
        text(
            "UPDATE cases SET state = :new, row_version = row_version + 1, updated_at = :now"
            " WHERE id = :id"
        ),
        {"new": new, "now": now, "id": case_id},
    )
    _audit(
        conn,
        case_id=case_id,
        actor=actor,
        old=old,
        new=new,
        rule_id=rule_id,
        version=case.rule_version if rule_id else None,
        reason=reason,
        now=now,
    )


def note_case(conn: Connection, case_id: int, *, actor: str, reason: str, now: datetime) -> None:
    """Add to the history of a case without moving it."""
    state = conn.execute(
        text("SELECT state FROM cases WHERE id = :id"), {"id": case_id}
    ).scalar_one()
    _audit(
        conn,
        case_id=case_id,
        actor=actor,
        old=state,
        new=state,
        rule_id=None,
        version=None,
        reason=reason,
        now=now,
    )


def _audit(conn, *, case_id, actor, old, new, rule_id, version, reason, now) -> None:
    conn.execute(
        text(
            "INSERT INTO audit_events (case_id, actor, from_state, to_state, rule_id,"
            " rule_version, reason, happened_at)"
            " VALUES (:case_id, :actor, :old, :new, :rule_id, :version, :reason, :now)"
        ),
        {
            "case_id": case_id,
            "actor": actor,
            "old": old,
            "new": new,
            "rule_id": rule_id,
            "version": version,
            "reason": reason,
            "now": now,
        },
    )
