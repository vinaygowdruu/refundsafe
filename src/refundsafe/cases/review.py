"""What a person can do with a case in manual review.

They can only ask for another look. The bank's answer and the rules still decide, so nobody
can push a refund through, skip an approval or create a second payment.
"""

from datetime import datetime

from sqlalchemy import Connection, Engine, text

from refundsafe.cases.decide import apply_decision
from refundsafe.cases.people import actor_name, check_person, check_reason
from refundsafe.cases.states import State
from refundsafe.cases.store import move_case
from refundsafe.money.bank_client import BankClient
from refundsafe.rules.engine import Action, BankStatus, PaymentKind, deadline
from refundsafe.rules.store import RulesUnavailable, load_rules


class ReviewRefused(RuntimeError):
    """The case cannot move on yet. Nothing was changed."""


def review_case(
    engine: Engine, bank: BankClient, case_id: int, user_id: int, *, reason: str, now: datetime
) -> State:
    """Look at a case again. Returns its new state."""
    reason = check_reason(reason)
    with engine.connect() as conn:
        case, movement = _read(conn, case_id, user_id)
    if movement is None:
        # The bank is called with no database transaction open.
        status, conflict = bank.payment(case.transaction_id, case.kind, case.amount_paise)
        if conflict:
            raise ReviewRefused(f"The bank disagrees: {conflict}")
        if status is None:
            raise ReviewRefused("The bank did not answer. Try again later")
    with engine.begin() as conn:
        case, movement = _read(conn, case_id, user_id)
        if movement is not None:
            return _check_movement_again(conn, case, movement, user_id, reason, now)
        return _decide_again(conn, case, status, user_id, reason, now)


def _read(conn: Connection, case_id: int, user_id: int):
    case = conn.execute(
        text(
            "SELECT c.id, c.state, c.rule_version, p.id AS payment_id, p.transaction_id, p.kind,"
            " p.amount_paise, p.paid_at FROM cases c JOIN payments p ON p.id = c.payment_id"
            " WHERE c.id = :id FOR UPDATE OF c"
        ),
        {"id": case_id},
    ).one()
    check_person(conn, user_id, case_id, role="OPERATIONS", who="operations")
    if case.state != State.MANUAL_REVIEW:
        raise ReviewRefused("The case is not waiting for a person")
    movement = conn.execute(
        text("SELECT * FROM movements WHERE case_id = :id ORDER BY id DESC LIMIT 1"),
        {"id": case_id},
    ).one_or_none()
    if movement and movement.status == "REFUSED":
        raise ReviewRefused("The bank refused for good. Record how the customer was paid instead")
    return case, movement


def _check_movement_again(conn, case, movement, user_id, reason, now) -> State:
    """Let the worker ask the bank about the same key again."""
    conn.execute(
        text("UPDATE movements SET checks_made = 0, next_check_at = NULL WHERE id = :id"),
        {"id": movement.id},
    )
    new = State.REVERSING if movement.kind == "REVERSAL" else State.COMPENSATING
    reason = f"Check the bank again: {reason}"
    move_case(conn, case.id, new, actor=actor_name(user_id), reason=reason, now=now)
    return new


def _decide_again(conn, case, status: BankStatus, user_id, reason, now) -> State:
    conn.execute(
        text("UPDATE payments SET bank_status = :s WHERE id = :id"),
        {"s": status, "id": case.payment_id},
    )
    if case.rule_version is None:
        try:
            rules = load_rules(conn, now)
        except RulesUnavailable as error:
            raise ReviewRefused(f"The rules are still missing: {error}") from error
        conn.execute(
            text("UPDATE cases SET deadline = :due, rule_version = :version WHERE id = :id"),
            {
                "due": deadline(PaymentKind(case.kind), case.paid_at, rules),
                "version": rules.version,
                "id": case.id,
            },
        )
    if status is BankStatus.PENDING:
        raise ReviewRefused("The payment is still pending at the bank")
    decision = apply_decision(
        conn, case.id, status, actor=actor_name(user_id), now=now, note=reason
    )
    return {
        Action.REVERSE: State.READY,
        Action.ASK_APPROVAL: State.AWAITING_APPROVAL,
        Action.REJECT: State.REJECTED,
    }[decision.action]
