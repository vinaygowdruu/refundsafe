"""Decision D9: the bank refused for good, and the customer was paid some other way."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from conftest import ist
from refundsafe.cases.other_payment import (
    PaymentRefused,
    decide_other_payment,
    propose_other_payment,
)
from refundsafe.cases.people import NotAllowed
from refundsafe.money.bank_client import BankClient
from test_people import add_user, customer_of

LATE = ist(2027, 1, 4)  # two days after the deadline


@pytest.fixture
def operator(world):
    return add_user(world, "mina", "OPERATIONS")


@pytest.fixture
def approver(world):
    return add_user(world, "ravi", "APPROVER")


@pytest.fixture
def refused(world):
    """The bank refused to return Rs 2,000, on the deadline date."""
    case_id = world.failed_payment()
    world.fault("REFUSE")
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    return case_id


def propose(world, case_id, user, *, amount=200_000, reference="NEFT-1", paid_at=None):
    with world.app.begin() as conn:
        propose_other_payment(
            conn,
            case_id,
            user,
            amount=amount,
            reference=reference,
            paid_at=paid_at or world.now,
            reason="Account closed, paid to the new one",
            now=world.now,
        )


def decide(world, case_id, user, *, approved=True, reason="Seen on the statement", bank=None):
    bank = bank or BankClient(world.http)
    return decide_other_payment(
        world.app, bank, case_id, user, approved=approved, reason=reason, now=world.now
    )


def test_paid_another_way_on_time(world, refused, operator, approver):
    propose(world, refused, operator)
    assert world.state(refused) == "MANUAL_REVIEW"  # not finished until someone else agrees
    assert world.owed(refused) == (-200_000, 0)
    assert decide(world, refused, approver) == "PAID_ANOTHER_WAY"
    assert world.owed(refused) == (0, 0)
    assert "NEFT-1" in world.reason(refused)
    world.run()
    assert world.paid() == {}  # RefundSafe itself moved nothing


def test_late_payment_must_include_compensation(world, refused, operator, approver):
    world.set_time(LATE)
    with pytest.raises(PaymentRefused, match=r"2,200\.00"):
        propose(world, refused, operator, amount=200_000)
    propose(world, refused, operator, amount=220_000)
    decide(world, refused, approver)
    assert world.owed(refused) == (0, 0)
    expense = world.row(
        "SELECT sum(debit_paise) AS n FROM ledger_entries WHERE account = 'COMPENSATION_EXPENSE'"
    ).n
    assert expense == 20_000


def test_compensation_counts_to_the_day_of_payment_not_of_approval(
    world, refused, operator, approver
):
    propose(world, refused, operator)
    world.set_time(ist(2027, 1, 20))
    decide(world, refused, approver)
    assert world.owed(refused) == (0, 0)


def test_only_the_compensation_was_refused(world, operator, approver):
    case_id = world.failed_payment()
    world.set_time(LATE)
    world.run(
        world.worker(at=lambda p: world.fault("REFUSE") if p == "reversal confirmed" else None)
    )
    assert world.state(case_id) == "MANUAL_REVIEW"
    world.set_time(ist(2027, 1, 10))
    with pytest.raises(PaymentRefused, match=r"200\.00"):
        propose(world, case_id, operator, amount=220_000)
    propose(world, case_id, operator, amount=20_000)
    decide(world, case_id, approver)
    assert world.owed(case_id) == (0, 0)
    assert world.paid() == {("UPI1", "REVERSAL"): [200_000]}


def test_it_cannot_be_used_without_the_banks_final_no(world, operator):
    case_id = world.failed_payment()
    with pytest.raises(PaymentRefused, match="not waiting"):
        propose(world, case_id, operator)
    world.fault("TIMEOUT_AFTER")
    world.fault("NO_REPLY", op="STATUS", times=5)
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    with pytest.raises(PaymentRefused, match="has not refused"):
        propose(world, case_id, operator)


def test_one_person_cannot_do_it_alone(world, refused, operator, approver):
    with pytest.raises(NotAllowed, match="Only operations"):
        propose(world, refused, approver)
    propose(world, refused, operator)
    with pytest.raises(NotAllowed, match="Only an approver"):
        decide(world, refused, operator)
    with world.owner.begin() as conn:  # mina is given a new job
        conn.execute(text("UPDATE users SET role = 'APPROVER' WHERE id = :id"), {"id": operator})
    with pytest.raises(NotAllowed, match="already worked"):
        decide(world, refused, operator)


def test_nobody_handles_their_own_refund(world, refused, operator):
    me = customer_of(world)
    with pytest.raises(NotAllowed, match="own refund"):
        propose(world, refused, add_user(world, "a", "OPERATIONS", me))
    propose(world, refused, operator)
    with pytest.raises(NotAllowed, match="own refund"):
        decide(world, refused, add_user(world, "b", "APPROVER", me))


def test_nothing_to_decide(world, refused, approver):
    with pytest.raises(PaymentRefused, match="No payment"):
        decide(world, refused, approver)


@pytest.mark.parametrize("reference", ["", "  "])
def test_a_reference_is_needed(world, refused, operator, reference):
    with pytest.raises(PaymentRefused, match="reference"):
        propose(world, refused, operator, reference=reference)


def test_payment_date_must_make_sense(world, refused, operator):
    with pytest.raises(PaymentRefused, match="future"):
        propose(world, refused, operator, paid_at=world.now + timedelta(seconds=1))
    with pytest.raises(PaymentRefused, match="before the bank"):
        propose(world, refused, operator, paid_at=world.now - timedelta(days=1))


def test_one_reference_cannot_close_two_cases(world, refused, operator):
    other = world.failed_payment("UPI2")
    world.fault("REFUSE")
    world.run()
    propose(world, refused, operator, reference="NEFT-1")
    with pytest.raises(PaymentRefused, match="already used"):
        propose(world, other, operator, reference=" neft-1 ")


def test_one_payment_at_a_time(world, refused, operator):
    propose(world, refused, operator)
    with pytest.raises(PaymentRefused, match="already"):
        propose(world, refused, operator, reference="NEFT-2")


def test_declined_then_corrected(world, refused, operator, approver):
    propose(world, refused, operator, reference="WRONG")
    assert decide(world, refused, approver, approved=False) == "MANUAL_REVIEW"
    assert world.owed(refused) == (-200_000, 0)
    propose(world, refused, operator, reference="RIGHT")
    with pytest.raises(NotAllowed, match="already worked"):
        decide(world, refused, approver)
    assert decide(world, refused, add_user(world, "dev", "APPROVER")) == "PAID_ANOTHER_WAY"


def test_two_approvers_at_once_close_it_once(world, refused, operator):
    propose(world, refused, operator)
    users = [add_user(world, f"a{n}", "APPROVER") for n in range(6)]

    def attempt(user):
        try:
            decide(world, refused, user)
            return 1
        except PaymentRefused:
            return 0

    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(attempt, users)) == 1
    assert world.owed(refused) == (0, 0)


def test_the_bank_is_asked_once_more_before_closing(world, refused, operator, approver):
    """If the bank did pay after all, closing the case would hide a double payment."""
    propose(world, refused, operator)
    with world.bank_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE bank_movements SET status = 'COMPLETED', reason = NULL,"
                " bank_reference = 'B', completed_at = now()"
            )
        )
    with pytest.raises(PaymentRefused, match="COMPLETED"):
        decide(world, refused, approver)
    assert world.state(refused) == "MANUAL_REVIEW"


def test_no_reply_from_the_bank_changes_nothing(world, refused, operator, approver):
    propose(world, refused, operator)
    world.fault("NO_REPLY", op="STATUS")
    with pytest.raises(PaymentRefused, match="did not answer"):
        decide(world, refused, approver)
    assert decide(world, refused, approver) == "PAID_ANOTHER_WAY"


def test_a_key_the_bank_forgot_does_not_block_closing(world, refused, operator, approver):
    world.settings(forget_after_hours=24)
    propose(world, refused, operator)
    world.set_time(world.now + timedelta(days=2))
    assert decide(world, refused, approver) == "PAID_ANOTHER_WAY"


@pytest.mark.parametrize("sql", ["UPDATE other_payments SET status = 'PROPOSED'"])
def test_a_decision_is_final_in_the_database(world, refused, operator, approver, sql):
    propose(world, refused, operator)
    decide(world, refused, approver)
    with pytest.raises(DBAPIError, match="already decided"), world.app.begin() as conn:
        conn.execute(text(sql))
