"""Applies the rules to an open case."""

from datetime import datetime

from sqlalchemy import Connection, text

from refundsafe.cases.states import State
from refundsafe.cases.store import move_case
from refundsafe.money.ledger import Event, post
from refundsafe.rules.engine import Action, BankStatus, Decision, decide, indian_date
from refundsafe.rules.store import load_version

NEXT = {
    Action.REVERSE: State.READY,
    Action.ASK_APPROVAL: State.AWAITING_APPROVAL,
    Action.ASK_PERSON: State.MANUAL_REVIEW,
    Action.REJECT: State.REJECTED,
}


def apply_decision(
    conn: Connection, case_id: int, status: BankStatus, *, actor: str, now: datetime, note: str = ""
) -> Decision:
    """Decide with the rules of the case, and move it. The caller commits."""
    case = conn.execute(
        text(
            "SELECT c.deadline, c.rule_version, p.amount_paise FROM cases c"
            " JOIN payments p ON p.id = c.payment_id WHERE c.id = :id FOR UPDATE OF c"
        ),
        {"id": case_id},
    ).one()
    rules = load_version(conn, case.rule_version)
    decision = decide(status, case.amount_paise, indian_date(now), case.deadline, rules)
    if decision.action is Action.WAIT:
        return decision
    move_case(
        conn,
        case_id,
        NEXT[decision.action],
        actor=actor,
        reason=f"{decision.reason}. {note}" if note else decision.reason,
        rule_id=decision.rule_id,
        now=now,
    )
    is_owed = conn.execute(
        text(
            "SELECT EXISTS (SELECT FROM ledger_transactions"
            " WHERE case_id = :id AND event = 'REFUND_DUE')"
        ),
        {"id": case_id},
    ).scalar_one()
    if status is BankStatus.FAILED and not is_owed:
        post(conn, case_id, Event.REFUND_DUE, case.amount_paise, now=now)
    if decision.action is Action.REJECT and is_owed:
        post(conn, case_id, Event.REFUND_CANCELLED, case.amount_paise, now=now)
    return decision
