"""M4: finding failed payments, approvals, and cases that need a person."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import text

from conftest import ist
from refundsafe.cases.approvals import NotAllowed, decide_approval
from refundsafe.cases.review import ReviewRefused, review_case
from refundsafe.detector import detector as detector_module
from refundsafe.detector.detector import Detector
from refundsafe.money.bank_client import BankClient
from refundsafe.rules.store import RulesUnavailable, load_rules

LARGE = 1_500_000  # Rs 15,000


@pytest.fixture
def naps():
    return []


@pytest.fixture
def detect(world, naps):
    detector = Detector(
        world.app, BankClient(world.http), clock=lambda: world.now, sleep=naps.append
    )
    return detector.run_once


def add_user(world, name, role, customer_id=None):
    with world.owner.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO users (username, role, customer_id) VALUES (:n, :r, :c) RETURNING id"
            ),
            {"n": name, "r": role, "c": customer_id},
        ).scalar_one()


def customer_of(world, ref="UPI1"):
    sql = "SELECT customer_id FROM payments WHERE transaction_id = :ref"
    return world.row(sql, ref=ref).customer_id


def case_of(world, ref="UPI1"):
    sql = (
        "SELECT c.* FROM cases c JOIN payments p ON p.id = c.payment_id"
        " WHERE p.transaction_id = :ref"
    )
    with world.app.connect() as conn:
        return conn.execute(text(sql), {"ref": ref}).one_or_none()


def approve(world, user_id, *, case_id=None, approved=True, reason="Checked with the bank"):
    with world.app.begin() as conn:
        case_id = case_id or case_of(world).id
        decide_approval(conn, case_id, user_id, approved=approved, reason=reason, now=world.now)


def review(world, user_id, reason="Looked into it"):
    bank = BankClient(world.http)
    return review_case(world.app, bank, case_of(world).id, user_id, reason=reason, now=world.now)


# 4.1 Detector


def test_failed_payment_is_returned_without_a_complaint(world, detect):
    world.payment("UPI1")
    assert detect() == 1
    case = case_of(world)
    assert case.state == "READY"
    world.run()
    world.check_closed(case.id)
    assert world.row("SELECT count(*) AS n FROM complaints").n == 0


def test_successful_payment_gets_no_case_and_is_not_asked_about_again(world, detect):
    world.payment("UPI1", bank="SUCCEEDED")
    assert detect() == 0
    assert case_of(world) is None
    assert world.row("SELECT bank_status FROM payments").bank_status == "SUCCEEDED"


def test_detecting_again_changes_nothing(world, detect):
    world.payment("UPI1")
    detect()
    before = case_of(world)
    assert detect() == 0
    assert case_of(world) == before


def test_eight_detectors_at_once_make_one_case_each(world):
    for n in range(10):
        world.payment(f"UPI{n}")

    def run(_):
        bank = BankClient(world.http)
        return Detector(world.app, bank, clock=lambda: world.now, sleep=lambda s: None).run_once()

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(run, range(8))) == 10
    assert world.row("SELECT count(*) AS n FROM cases").n == 10
    assert world.row("SELECT count(*) AS n FROM ledger_transactions").n == 10


def test_one_strange_payment_does_not_stop_the_others(world, detect):
    world.payment("UPI1")
    with world.owner.begin() as conn:
        conn.execute(text("UPDATE payments SET transaction_id = 'UNKNOWN-TO-BANK'"))
    world.payment("UPI2")
    assert detect() == 2
    assert case_of(world, "UPI2").state == "READY"
    strange = case_of(world, "UNKNOWN-TO-BANK")
    assert strange.state == "MANUAL_REVIEW"
    assert "disagrees" in world.reason(strange.id)


def test_other_amount_at_the_bank_goes_to_a_person(world, detect):
    world.payment("UPI1")
    with world.owner.begin() as conn:
        conn.execute(text("UPDATE payments SET amount_paise = 999"))
    detect()
    assert case_of(world).state == "MANUAL_REVIEW"
    world.run()
    assert world.paid() == {}


@pytest.mark.parametrize(("day", "found"), [(1, 0), (2, 1)])
def test_silent_bank_goes_to_a_person_only_on_the_deadline(world, naps, day, found):
    class Silent(BankClient):
        def payment(self, *asked):
            return None, None

    world.payment("UPI1")
    world.set_time(ist(2027, 1, day))
    detector = Detector(world.app, Silent(world.http), clock=lambda: world.now, sleep=naps.append)
    assert detector.run_once() == found
    assert (case_of(world) is not None) == bool(found)


# 4.2 Still pending


def test_pending_payment_waits_until_the_deadline_date(world, detect):
    world.payment("UPI1", bank="PENDING")
    world.set_time(ist(2027, 1, 1, 23, 59))
    assert detect() == 0
    assert case_of(world) is None
    world.set_time(ist(2027, 1, 2, 0, 0))
    assert detect() == 1
    assert case_of(world).state == "MANUAL_REVIEW"
    world.run()
    assert world.paid() == {}
    assert world.owed(case_of(world).id) == (0, 0)  # nobody knows yet that anything is owed


def test_pending_then_failed_before_the_deadline_needs_no_person(world, detect):
    world.payment("UPI1", bank="PENDING")
    world.set_time(ist(2027, 1, 1))
    detect()
    world.http.patch("/sim/payments/UPI1", json={"status": "FAILED"})
    assert detect() == 1
    assert case_of(world).state == "READY"


# 4.3 Approvals


@pytest.mark.parametrize(
    ("amount", "state"), [(1_000_000, "READY"), (1_000_001, "AWAITING_APPROVAL")]
)
def test_only_above_ten_thousand_needs_approval(world, detect, amount, state):
    world.payment("UPI1", amount=amount)
    detect()
    assert case_of(world).state == state


@pytest.fixture
def large(world, detect):
    world.payment("UPI1", amount=LARGE)
    detect()
    world.run()
    assert world.paid() == {}  # nothing moves before the approval
    return case_of(world).id


def test_approved_payment_is_returned(world, large):
    approver = add_user(world, "ravi", "APPROVER")
    approve(world, approver)
    world.run()
    assert world.state(large) == "CLOSED"
    assert world.paid() == {("UPI1", "REVERSAL"): [LARGE]}
    row = world.row("SELECT * FROM approvals")
    assert (row.approver_id, row.decision, row.reason) == (
        approver,
        "APPROVED",
        "Checked with the bank",
    )


def test_t8_approver_cannot_approve_their_own_refund(world, large):
    approver = add_user(world, "asha", "APPROVER", customer_id=customer_of(world))
    with pytest.raises(NotAllowed, match="own refund"):
        approve(world, approver)
    assert world.state(large) == "AWAITING_APPROVAL"
    assert world.row("SELECT count(*) AS n FROM approvals").n == 0


def test_t8_someone_who_worked_on_the_case_cannot_approve_it(world, large):
    user = add_user(world, "ravi", "OPERATIONS")
    approve(world, add_user(world, "mina", "APPROVER"), approved=False)
    review(world, user)
    with world.owner.begin() as conn:  # ravi is given a new job
        conn.execute(text("UPDATE users SET role = 'APPROVER' WHERE id = :id"), {"id": user})
    with pytest.raises(NotAllowed, match="already worked"):
        approve(world, user)


@pytest.mark.parametrize("role", ["OPERATIONS", "AUDITOR", "CUSTOMER"])
def test_only_approvers_approve(world, large, role):
    customer = customer_of(world) if role == "CUSTOMER" else None
    with pytest.raises(NotAllowed, match="Only an approver"):
        approve(world, add_user(world, "x", role, customer))


def test_unknown_user_cannot_approve(world, large):
    with pytest.raises(NotAllowed):
        approve(world, 999)


@pytest.mark.parametrize("reason", ["", "   "])
def test_a_reason_is_needed(world, large, reason):
    with pytest.raises(NotAllowed, match="reason"):
        approve(world, add_user(world, "ravi", "APPROVER"), reason=reason)


def test_only_a_waiting_case_can_be_approved(world):
    case_id = world.failed_payment()
    with pytest.raises(NotAllowed, match="not waiting"):
        approve(world, add_user(world, "ravi", "APPROVER"), case_id=case_id)


def test_two_approvers_at_once_give_one_decision(world, large):
    users = [add_user(world, f"a{n}", "APPROVER") for n in range(8)]

    def attempt(user):
        try:
            approve(world, user, approved=user % 2 == 0)
            return 1
        except NotAllowed:
            return 0

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, users)) == 1
    assert world.row("SELECT count(*) AS n FROM approvals").n == 1


# 4.4 Manual review


@pytest.fixture
def operator(world):
    return add_user(world, "op", "OPERATIONS")


def test_declined_refund_cannot_be_pushed_through_by_one_person(world, large, operator):
    """Operations can only send it back for approval, and a different approver must agree."""
    first = add_user(world, "ravi", "APPROVER")
    approve(world, first, approved=False, reason="Looks odd")
    assert world.state(large) == "MANUAL_REVIEW"
    assert review(world, operator) == "AWAITING_APPROVAL"
    world.run()
    assert world.paid() == {}
    with pytest.raises(NotAllowed, match="already worked"):
        approve(world, first)
    approve(world, add_user(world, "mina", "APPROVER"))
    world.run()
    assert world.state(large) == "CLOSED"
    assert world.owed(large) == (0, 0)


def test_pending_case_is_returned_once_the_bank_says_it_failed(world, detect, operator):
    world.payment("UPI1", bank="PENDING")
    detect()
    with pytest.raises(ReviewRefused, match="still pending"):
        review(world, operator)
    world.http.patch("/sim/payments/UPI1", json={"status": "FAILED"})
    assert review(world, operator, "Bank called back") == "READY"
    assert "Bank called back" in world.reason(case_of(world).id)
    world.run()
    world.check_closed(case_of(world).id)


def test_case_is_rejected_only_when_the_bank_says_the_payment_succeeded(world, large, operator):
    approve(world, add_user(world, "ravi", "APPROVER"), approved=False)
    world.http.patch("/sim/payments/UPI1", json={"status": "SUCCEEDED"})
    assert review(world, operator) == "REJECTED"
    assert world.owed(large) == (0, 0)  # reversed in the ledger, not deleted
    assert world.row("SELECT count(*) AS n FROM ledger_transactions").n == 2


def test_unclear_reversal_can_be_checked_again(world, operator):
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    world.fault("NO_REPLY", op="STATUS", times=5)
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert review(world, operator) == "REVERSING"
    world.run()
    world.check_closed(case_id)
    assert world.calls("PAY") == 1
    assert world.row("SELECT count(*) AS n FROM movements").n == 1  # no new key


def test_a_review_gives_five_new_checks(world, operator):
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    world.fault("NO_REPLY", op="STATUS", times=9)
    world.run()
    review(world, operator)
    world.run()  # four more without a reply, and the fifth is answered
    world.check_closed(case_id)


def test_unclear_compensation_can_be_checked_again(world, operator):
    case_id = world.failed_payment()
    world.set_time(ist(2027, 1, 4))

    def lose(point):
        if point == "reversal confirmed":
            world.fault("TIMEOUT_AFTER")
            world.fault("NO_REPLY", op="STATUS", times=5)

    world.run(world.worker(at=lose))
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert review(world, operator) == "COMPENSATING"
    world.run()
    world.check_closed(case_id, compensation=20_000)


def test_checking_again_does_not_resend_after_24_hours(world, operator):
    case_id = world.failed_payment(paid_at=ist(2027, 1, 2))
    world.fault("TIMEOUT_BEFORE", times=20)
    world.run()
    calls = world.calls("PAY")
    world.set_time(world.now + timedelta(hours=25))
    review(world, operator)
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert world.calls("PAY") == calls


def test_looking_again_does_not_help_after_a_final_refusal(world, operator):
    """The way out is in test_paid_another_way.py."""
    case_id = world.failed_payment()
    world.fault("REFUSE")
    world.run()
    with pytest.raises(ReviewRefused, match="refused for good"):
        review(world, operator)
    assert world.state(case_id) == "MANUAL_REVIEW"


def test_who_may_review(world, detect, operator):
    world.payment("UPI1", bank="PENDING")
    detect()
    with pytest.raises(NotAllowed, match="Only operations"):
        review(world, add_user(world, "ravi", "APPROVER"))
    with pytest.raises(NotAllowed, match="own refund"):
        review(world, add_user(world, "me", "OPERATIONS", customer_of(world)))
    with pytest.raises(NotAllowed, match="reason"):
        review(world, operator, " ")


def test_only_a_case_in_manual_review_can_be_reviewed(world, operator):
    world.failed_payment()
    with pytest.raises(ReviewRefused, match="not waiting"):
        review(world, operator)


def test_no_reply_during_a_review_changes_nothing(world, detect, operator):
    world.payment("UPI1", bank="PENDING")
    detect()

    class Silent(BankClient):
        def payment(self, *asked):
            return None, None

    with pytest.raises(ReviewRefused, match="did not answer"):
        review_case(
            world.app, Silent(world.http), case_of(world).id, operator, reason="x", now=world.now
        )


# 4.5 Missing rules


def test_t6_missing_rules_three_tries_then_a_person(world, detect, naps, operator):
    world.set_time(ist(2026, 12, 20))  # before any rules are in force
    world.payment("UPI1", paid_at=ist(2026, 12, 19))
    assert detect() == 1
    assert len(naps) == 2  # three tries, with a wait between them
    case = case_of(world)
    assert (case.state, case.rule_version) == ("MANUAL_REVIEW", None)
    assert "No rules" in world.reason(case.id)
    world.run()
    assert world.paid() == {}
    with pytest.raises(ReviewRefused, match="rules"):
        review(world, operator)

    world.set_time(ist(2026, 12, 24))  # the rules are in force now
    assert review(world, operator) == "READY"
    assert case_of(world).rule_version == 1
    world.run()
    assert world.state(case.id) == "CLOSED"
    assert world.paid()[("UPI1", "CREDIT")] == [40_000]  # four days late


def test_rules_that_load_on_the_third_try_need_no_person(world, detect, naps, monkeypatch):
    tries = []

    def flaky(conn, now):
        tries.append(now)
        if len(tries) < 3:
            raise RulesUnavailable("try again")
        return load_rules(conn, now)

    monkeypatch.setattr(detector_module, "load_rules", flaky)
    world.payment("UPI1")
    detect()
    assert len(tries) == 3
    assert case_of(world).state == "READY"
