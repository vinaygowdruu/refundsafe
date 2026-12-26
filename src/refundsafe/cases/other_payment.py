"""Closes a case that was paid another way, after the bank refused for good (decision D9).

It needs three things: the bank's final refusal, a second person, and a payment reference.
"""

from datetime import datetime

from sqlalchemy import Connection, Engine, Row, text
from sqlalchemy.exc import IntegrityError

from refundsafe.cases.people import (
    NotAllowed,
    actor_name,
    check_person,
    check_reason,
    has_worked_on,
)
from refundsafe.cases.states import State
from refundsafe.cases.store import move_case, note_case
from refundsafe.masking import mask_phones
from refundsafe.money.amount import check_paise
from refundsafe.money.bank_client import BankClient, Outcome
from refundsafe.money.ledger import Account, Event, balances, post
from refundsafe.rules.engine import compensation
from refundsafe.rules.store import load_version


class PaymentRefused(RuntimeError):
    """The case cannot be closed this way. Nothing was changed."""


def propose_other_payment(
    conn: Connection,
    case_id: int,
    user_id: int,
    *,
    amount: int,
    reference: str,
    paid_at: datetime,
    reason: str,
    now: datetime,
) -> None:
    """Operations records how the customer was paid. The caller commits."""
    check_paise(amount)
    reason = check_reason(reason)
    reference = mask_phones(reference.replace("\x00", "").strip().upper())
    if not reference:
        raise PaymentRefused("A payment reference is needed")
    case = _lock(conn, case_id)
    check_person(conn, user_id, case_id, role="OPERATIONS", who="operations")
    movement = _refused_movement(conn, case)
    if paid_at > now:
        raise PaymentRefused("The payment date is in the future")
    if paid_at < movement.first_sent_at:
        raise PaymentRefused("The payment was made before the bank was asked")

    refund, extra = _owed(conn, case, movement, paid_at)
    if amount != refund + extra:
        raise PaymentRefused(
            f"The customer is owed Rs {(refund + extra) / 100:,.2f}, including"
            f" Rs {extra / 100:,.2f} compensation"
        )
    try:
        with conn.begin_nested():
            conn.execute(
                text(
                    "INSERT INTO other_payments (case_id, refund_paise, compensation_paise,"
                    " reference, paid_at, proposed_by, proposed_at) VALUES (:case_id, :refund,"
                    " :extra, :reference, :paid_at, :user_id, :now)"
                ),
                {
                    "case_id": case_id,
                    "refund": refund,
                    "extra": extra,
                    "reference": reference,
                    "paid_at": paid_at,
                    "user_id": user_id,
                    "now": now,
                },
            )
    except IntegrityError as error:
        raise PaymentRefused(
            "This reference is already used, or the case already has a payment to decide on"
        ) from error
    note_case(
        conn,
        case_id,
        actor=actor_name(user_id),
        reason=f"Says it was paid another way, reference {reference}: {reason}",
        now=now,
    )


def decide_other_payment(
    engine: Engine,
    bank: BankClient,
    case_id: int,
    user_id: int,
    *,
    approved: bool,
    reason: str,
    now: datetime,
) -> State:
    """A second person agrees or declines. Returns the case's state."""
    reason = check_reason(reason)
    with engine.connect() as conn:
        case, movement, _ = _read_for_decision(conn, case_id, user_id)
    if approved:
        # Asked with no database transaction open. "Not found" is fine: a bank may forget old
        # keys, and its refusal is already in our records.
        kind, amount = movement.kind, movement.amount_paise
        outcome = bank.check(kind, movement.key, case.transaction_id, amount).outcome
        if outcome is Outcome.UNCLEAR:
            raise PaymentRefused("The bank did not answer. Try again later")
        if outcome not in (Outcome.REFUSED, Outcome.NOT_FOUND):
            raise PaymentRefused(f"The bank now says {outcome}, so it may have paid after all")

    with engine.begin() as conn:
        case, movement, payment = _read_for_decision(conn, case_id, user_id)
        conn.execute(
            text(
                "UPDATE other_payments SET status = :status, decided_by = :user_id,"
                " decided_at = :now WHERE id = :id"
            ),
            {
                "status": "APPROVED" if approved else "DECLINED",
                "user_id": user_id,
                "now": now,
                "id": payment.id,
            },
        )
        actor = actor_name(user_id)
        if not approved:
            note = f"Declined the payment with reference {payment.reference}: {reason}"
            note_case(conn, case_id, actor=actor, reason=note, now=now)
            return State.MANUAL_REVIEW

        if payment.refund_paise:
            post(conn, case_id, Event.REFUND_PAID_ANOTHER_WAY, payment.refund_paise, now=now)
        if payment.compensation_paise:
            extra = payment.compensation_paise
            if movement.kind == "REVERSAL":  # not in the books yet
                post(conn, case_id, Event.COMPENSATION_DUE, extra, now=now)
            post(conn, case_id, Event.COMPENSATION_PAID_ANOTHER_WAY, extra, now=now)
        found = balances(conn, case_id)
        if found[Account.REFUND_OWED] or found[Account.COMPENSATION_OWED]:
            raise RuntimeError(f"Case {case_id} still owes money: {found}")
        move_case(
            conn,
            case_id,
            State.PAID_ANOTHER_WAY,
            actor=actor,
            reason=f"Paid another way, reference {payment.reference}: {reason}",
            now=now,
        )
        return State.PAID_ANOTHER_WAY


def _lock(conn: Connection, case_id: int) -> Row:
    return conn.execute(
        text(
            "SELECT c.id, c.state, c.deadline, c.rule_version, p.transaction_id, p.amount_paise"
            " FROM cases c JOIN payments p ON p.id = c.payment_id WHERE c.id = :id"
            " FOR UPDATE OF c"
        ),
        {"id": case_id},
    ).one()


def _refused_movement(conn: Connection, case: Row) -> Row:
    if case.state != State.MANUAL_REVIEW:
        raise PaymentRefused("The case is not waiting for a person")
    movement = conn.execute(
        text("SELECT * FROM movements WHERE case_id = :id ORDER BY id DESC LIMIT 1"),
        {"id": case.id},
    ).one_or_none()
    if movement is None or movement.status != "REFUSED":
        raise PaymentRefused("The bank has not refused for good, so the normal way is still open")
    return movement


def _owed(conn: Connection, case: Row, movement: Row, paid_at: datetime) -> tuple[int, int]:
    """What the customer should have received: (refund, compensation)."""
    if movement.kind == "COMPENSATION":
        return 0, movement.amount_paise
    rules = load_version(conn, case.rule_version)
    return case.amount_paise, compensation(paid_at, case.deadline, rules)


def _read_for_decision(conn: Connection, case_id: int, user_id: int) -> tuple[Row, Row, Row]:
    case = _lock(conn, case_id)
    check_person(conn, user_id, case_id, role="APPROVER", who="an approver")
    movement = _refused_movement(conn, case)
    payment = conn.execute(
        text("SELECT * FROM other_payments WHERE case_id = :id AND status = 'PROPOSED'"),
        {"id": case_id},
    ).one_or_none()
    if payment is None:
        raise PaymentRefused("No payment is waiting for a decision")
    if has_worked_on(conn, user_id, case_id):
        raise NotAllowed("This person has already worked on the case")
    return case, movement, payment
