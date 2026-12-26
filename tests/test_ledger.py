"""Task 1.4: debits always equal credits."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from conftest import NOW, add_payment
from refundsafe.cases.store import open_case
from refundsafe.money.ledger import Account, Event, balances, post
from refundsafe.rules.store import load_rules


@pytest.fixture
def case_id(db, payment_id):
    return open_case(db, payment_id, load_rules(db, NOW), actor="detector", now=NOW).id


def check_now(conn):
    conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def add_raw(conn, case_id, entries, event="REFUND_DUE"):
    tx = conn.execute(
        text(
            "INSERT INTO ledger_transactions (case_id, event, recorded_at)"
            " VALUES (:c, :e, now()) RETURNING id"
        ),
        {"c": case_id, "e": event},
    ).scalar_one()
    for account, debit, credit in entries:
        conn.execute(
            text(
                "INSERT INTO ledger_entries (transaction_id, account, debit_paise, credit_paise)"
                " VALUES (:t, :a, :d, :c)"
            ),
            {"t": tx, "a": account, "d": debit, "c": credit},
        )
    return tx


def test_late_refund_ends_with_nothing_owed(db, case_id):
    post(db, case_id, Event.REFUND_DUE, 200_000, now=NOW)
    assert balances(db, case_id)[Account.REFUND_OWED] == -200_000
    post(db, case_id, Event.REVERSAL_CONFIRMED, 200_000, now=NOW)
    post(db, case_id, Event.COMPENSATION_DUE, 20_000, now=NOW)
    assert balances(db, case_id)[Account.COMPENSATION_OWED] == -20_000
    post(db, case_id, Event.COMPENSATION_CONFIRMED, 20_000, now=NOW)
    check_now(db)
    assert balances(db, case_id) == {
        Account.BANK_SETTLEMENT: -20_000,
        Account.REFUND_OWED: 0,
        Account.COMPENSATION_EXPENSE: 20_000,
        Account.COMPENSATION_OWED: 0,
    }


def test_dropped_refund_is_reversed_not_deleted(db, case_id):
    post(db, case_id, Event.REFUND_DUE, 200_000, now=NOW)
    post(db, case_id, Event.REFUND_CANCELLED, 200_000, now=NOW)
    check_now(db)
    assert set(balances(db, case_id).values()) == {0}
    assert db.execute(text("SELECT count(*) FROM ledger_transactions")).scalar_one() == 2


@pytest.mark.parametrize(
    "entries",
    [
        [("BANK_SETTLEMENT", 200, 0), ("REFUND_OWED", 0, 199)],
        [("BANK_SETTLEMENT", 200, 0)],
        [],
    ],
    ids=["one paisa short", "one side only", "empty"],
)
def test_unbalanced_entry_is_refused(db, case_id, entries):
    with pytest.raises(DBAPIError, match="does not balance"), db.begin_nested():
        add_raw(db, case_id, entries)
        check_now(db)


def test_unbalanced_entry_cannot_be_committed(app_engine, owner_engine, committed):
    with owner_engine.begin() as conn:
        payment_id = add_payment(conn)
    with app_engine.begin() as conn:
        case_id = open_case(conn, payment_id, load_rules(conn, NOW), actor="d", now=NOW).id
    with pytest.raises(DBAPIError, match="does not balance"), app_engine.begin() as conn:
        add_raw(conn, case_id, [("BANK_SETTLEMENT", 200, 0), ("REFUND_OWED", 0, 100)])
    with app_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ledger_transactions")).scalar_one() == 0


def test_nothing_can_be_added_to_an_old_transaction(app_engine, owner_engine, committed):
    with owner_engine.begin() as conn:
        payment_id = add_payment(conn)
    with app_engine.begin() as conn:
        case_id = open_case(conn, payment_id, load_rules(conn, NOW), actor="d", now=NOW).id
        post(conn, case_id, Event.REFUND_DUE, 200_000, now=NOW)
    with pytest.raises(DBAPIError, match="already recorded"), app_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ledger_entries (transaction_id, account, debit_paise, credit_paise)"
                " SELECT id, 'BANK_SETTLEMENT', 5, 0 FROM ledger_transactions"
            )
        )


def test_same_event_cannot_be_recorded_twice(db, case_id):
    post(db, case_id, Event.REFUND_DUE, 200_000, now=NOW)
    with pytest.raises(IntegrityError, match="case_id_event"), db.begin_nested():
        post(db, case_id, Event.REFUND_DUE, 200_000, now=NOW)


@pytest.mark.parametrize("amount", [0, -1, 1.5, True])
def test_amount_must_be_whole_paise(db, case_id, amount):
    with pytest.raises((TypeError, ValueError)):
        post(db, case_id, Event.REFUND_DUE, amount, now=NOW)
