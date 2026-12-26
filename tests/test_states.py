"""Task 1.6: a case can only move the way the design allows."""

from itertools import product

import pytest
from sqlalchemy import text

from conftest import NOW
from refundsafe.cases.states import MoveRefused, State, check_move
from refundsafe.cases.store import move_case, open_case
from refundsafe.rules.store import load_rules

S = State
# Typed out from section 3 of the design, not imported from the code.
DESIGN = {
    (S.OPEN, S.READY),
    (S.OPEN, S.AWAITING_APPROVAL),
    (S.OPEN, S.REJECTED),
    (S.OPEN, S.MANUAL_REVIEW),
    (S.AWAITING_APPROVAL, S.READY),
    (S.AWAITING_APPROVAL, S.MANUAL_REVIEW),
    (S.READY, S.REVERSING),
    (S.REVERSING, S.REVERSED),
    (S.REVERSING, S.MANUAL_REVIEW),
    (S.REVERSED, S.CLOSED),
    (S.REVERSED, S.COMPENSATING),
    (S.COMPENSATING, S.CLOSED),
    (S.COMPENSATING, S.MANUAL_REVIEW),
    (S.MANUAL_REVIEW, S.READY),
    (S.MANUAL_REVIEW, S.AWAITING_APPROVAL),
    (S.MANUAL_REVIEW, S.REVERSING),
    (S.MANUAL_REVIEW, S.COMPENSATING),
    (S.MANUAL_REVIEW, S.REJECTED),
    (S.MANUAL_REVIEW, S.PAID_ANOTHER_WAY),
}
REVERSAL, BOTH = {"REVERSAL"}, {"REVERSAL", "COMPENSATION"}


@pytest.mark.parametrize(("old", "new"), list(product(State, State)))
def test_only_moves_in_the_design_are_allowed(old, new):
    allowed = False
    for sent in (set(), REVERSAL, BOTH):
        try:
            check_move(old, new, sent)
            allowed = True
        except MoveRefused:
            pass
    assert allowed == ((old, new) in DESIGN)


@pytest.mark.parametrize(
    ("new", "sent", "allowed"),
    [
        (S.READY, set(), True),
        (S.READY, REVERSAL, False),
        (S.AWAITING_APPROVAL, set(), True),
        (S.AWAITING_APPROVAL, REVERSAL, False),
        (S.REVERSING, set(), False),
        (S.REVERSING, REVERSAL, True),
        (S.REVERSING, BOTH, False),
        (S.COMPENSATING, REVERSAL, False),
        (S.COMPENSATING, BOTH, True),
        (S.PAID_ANOTHER_WAY, set(), False),
        (S.PAID_ANOTHER_WAY, REVERSAL, True),
        (S.PAID_ANOTHER_WAY, BOTH, True),
        (S.REJECTED, set(), True),
        (S.REJECTED, REVERSAL, False),
        (S.REJECTED, BOTH, False),
    ],
)
def test_leaving_manual_review_depends_on_what_was_sent(new, sent, allowed):
    if allowed:
        check_move(S.MANUAL_REVIEW, new, sent)
    else:
        with pytest.raises(MoveRefused):
            check_move(S.MANUAL_REVIEW, new, sent)


@pytest.fixture
def case(db, payment_id):
    return open_case(db, payment_id, load_rules(db, NOW), actor="detector", now=NOW)


def test_move_is_saved_with_its_reason_and_rule(db, case):
    move_case(
        db, case.id, S.READY, actor="worker", reason="Within limit", rule_id="APPROVAL", now=NOW
    )
    row = db.execute(text("SELECT state, row_version FROM cases")).one()
    assert tuple(row) == ("READY", 2)
    event = db.execute(
        text(
            "SELECT actor, from_state, to_state, rule_id, rule_version, reason"
            " FROM audit_events ORDER BY id DESC LIMIT 1"
        )
    ).one()
    assert tuple(event) == ("worker", "OPEN", "READY", "APPROVAL", 1, "Within limit")


def test_refused_move_changes_nothing(db, case):
    with pytest.raises(MoveRefused, match="OPEN to CLOSED"):
        move_case(db, case.id, S.CLOSED, actor="worker", reason="x", now=NOW)
    assert db.execute(text("SELECT state FROM cases")).scalar_one() == "OPEN"
    assert db.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 1


def test_case_without_rules_can_only_wait_for_a_person(db, payment_id):
    case = open_case(db, payment_id, None, actor="detector", now=NOW)
    with pytest.raises(MoveRefused, match="no rules"):
        move_case(db, case.id, S.READY, actor="worker", reason="x", now=NOW)
    move_case(db, case.id, S.MANUAL_REVIEW, actor="worker", reason="Rules missing", now=NOW)


def test_unknown_case(db):
    with pytest.raises(LookupError):
        move_case(db, 999_999, S.READY, actor="worker", reason="x", now=NOW)
