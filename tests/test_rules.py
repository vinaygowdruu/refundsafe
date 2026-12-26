"""Tasks 1.1 and 1.2: deadlines, compensation and decisions."""

from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conftest import ist
from refundsafe.rules.engine import (
    Action,
    BankStatus,
    PaymentKind,
    RuleSet,
    compensation,
    days_late,
    deadline,
    decide,
    indian_date,
)

RULES = RuleSet(
    version=1,
    deadline_days={PaymentKind.TRANSFER: 1, PaymentKind.MERCHANT: 5},
    compensation_per_day=10_000,
    approval_above=1_000_000,
)
TRANSFER, MERCHANT = PaymentKind.TRANSFER, PaymentKind.MERCHANT


@pytest.mark.parametrize(
    ("kind", "paid_at", "expected"),
    [
        (TRANSFER, ist(2027, 1, 1), date(2027, 1, 2)),
        (MERCHANT, ist(2027, 1, 1), date(2027, 1, 6)),
        (TRANSFER, ist(2027, 1, 31), date(2027, 2, 1)),
        (TRANSFER, ist(2026, 12, 31), date(2027, 1, 1)),
        (MERCHANT, ist(2028, 2, 26), date(2028, 3, 2)),  # leap year
        (TRANSFER, ist(2027, 1, 1, 0, 0, 0), date(2027, 1, 2)),
        (TRANSFER, ist(2027, 1, 1, 23, 59, 59), date(2027, 1, 2)),
        # 19:00 UTC on 1 January is already 2 January in India.
        (TRANSFER, datetime(2027, 1, 1, 19, 0, tzinfo=UTC), date(2027, 1, 3)),
    ],
)
def test_deadline(kind, paid_at, expected):
    assert deadline(kind, paid_at, RULES) == expected


@pytest.mark.parametrize(
    ("reversed_at", "rupees"),
    [
        (ist(2027, 1, 1), 0),
        (ist(2027, 1, 2, 23, 59, 59), 0),  # on the deadline
        (ist(2027, 1, 3, 0, 0, 0), 100),  # one second later
        (ist(2027, 1, 3, 23, 59, 59), 100),
        (ist(2027, 1, 4), 200),  # the example in the requirements
    ],
)
def test_t4_compensation(reversed_at, rupees):
    due = deadline(TRANSFER, ist(2027, 1, 1), RULES)
    assert compensation(reversed_at, due, RULES) == rupees * 100


@given(
    paid_at=st.datetimes(datetime(2026, 1, 1), datetime(2030, 1, 1), timezones=st.just(UTC)),
    delay=st.timedeltas(timedelta(0), timedelta(days=60)),
    kind=st.sampled_from(PaymentKind),
)
def test_compensation_matches_counting_day_by_day(paid_at, delay, kind):
    back_at = paid_at + delay
    due = deadline(kind, paid_at, RULES)
    counted, day = 0, due + timedelta(days=1)
    while day <= indian_date(back_at):
        counted, day = counted + 1, day + timedelta(days=1)
    assert days_late(back_at, due) == counted
    assert compensation(back_at, due, RULES) == counted * 10_000


def test_time_without_a_time_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        deadline(TRANSFER, datetime(2027, 1, 1), RULES)


DUE = date(2027, 1, 2)


@pytest.mark.parametrize(
    ("status", "amount", "today", "action", "rule_id"),
    [
        (BankStatus.FAILED, 1, DUE, Action.REVERSE, "APPROVAL"),
        (BankStatus.FAILED, 999_999, DUE, Action.REVERSE, "APPROVAL"),
        (BankStatus.FAILED, 1_000_000, DUE, Action.REVERSE, "APPROVAL"),  # exactly 10,000
        (BankStatus.FAILED, 1_000_001, DUE, Action.ASK_APPROVAL, "APPROVAL"),
        (BankStatus.SUCCEEDED, 1, DUE, Action.REJECT, "STATUS"),
        (BankStatus.SUCCEEDED, 5_000_000, DUE, Action.REJECT, "STATUS"),
        (BankStatus.PENDING, 1, date(2027, 1, 1), Action.WAIT, "DEADLINE"),
        (BankStatus.PENDING, 1, DUE, Action.ASK_PERSON, "DEADLINE"),
        (BankStatus.PENDING, 1, date(2027, 1, 9), Action.ASK_PERSON, "DEADLINE"),
    ],
)
def test_decision(status, amount, today, action, rule_id):
    decision = decide(status, amount, today, DUE, RULES)
    assert (decision.action, decision.rule_id) == (action, rule_id)
    assert decision.rule_version == 1
    assert decision.reason


@pytest.mark.parametrize("amount", [0, -1, 10.0, "100", True])
def test_amount_must_be_whole_paise_above_zero(amount):
    with pytest.raises((TypeError, ValueError)):
        decide(BankStatus.FAILED, amount, DUE, DUE, RULES)
