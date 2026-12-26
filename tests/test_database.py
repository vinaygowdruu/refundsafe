"""Tasks 1.3 and 1.5: the database itself refuses unsafe records."""

import threading

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from conftest import NOW, add_payment, ist
from refundsafe.cases.store import open_case
from refundsafe.db import make_engine, rebuild_database
from refundsafe.money.ledger import Event, post
from refundsafe.rules.engine import PaymentKind
from refundsafe.rules.store import RulesUnavailable, load_rules


def refuse(conn, sql, match, **values):
    with pytest.raises(DBAPIError, match=match), conn.begin_nested():
        conn.execute(text(sql), values)
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


@pytest.fixture
def case_id(db, payment_id):
    return open_case(db, payment_id, load_rules(db, NOW), actor="detector", now=NOW).id


ADD_MOVEMENT = (
    "INSERT INTO movements (case_id, kind, key, amount_paise, first_sent_at)"
    " VALUES (:c, :k, :key, :a, now())"
)


def add_movement(conn, case_id, kind="REVERSAL", amount=200_000):
    key = f"rs:{case_id}:{kind.lower()}"
    conn.execute(text(ADD_MOVEMENT), {"c": case_id, "k": kind, "key": key, "a": amount})


def test_rules_version_1_is_loaded(db):
    rules = load_rules(db, NOW)
    assert rules.version == 1
    assert rules.deadline_days == {PaymentKind.TRANSFER: 1, PaymentKind.MERCHANT: 5}
    assert (rules.compensation_per_day, rules.approval_above) == (10_000, 1_000_000)


def test_incomplete_new_rules_never_fall_back_to_the_old_version(owner):
    owner.execute(
        text("INSERT INTO rules VALUES ('DEADLINE', 2, '{\"TRANSFER\": 1}', :at)"),
        {"at": ist(2027, 1, 1)},
    )
    with pytest.raises(RulesUnavailable):
        load_rules(owner, NOW)
    assert load_rules(owner, ist(2026, 12, 31)).version == 1  # not in force yet


def test_no_rules_at_all(owner):
    with pytest.raises(RulesUnavailable):
        load_rules(owner, ist(2020, 1, 1))


def test_opening_twice_gives_the_same_case(db, payment_id):
    rules = load_rules(db, NOW)
    first = open_case(db, payment_id, rules, actor="detector", now=NOW)
    second = open_case(db, payment_id, rules, actor="customer:1", now=NOW)
    assert first.created and not second.created
    assert first.id == second.id
    assert db.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 1


def test_second_case_for_a_payment_is_refused(db, payment_id, case_id):
    refuse(
        db,
        "INSERT INTO cases (reference, payment_id, opened_at) VALUES ('RS-X', :p, now())",
        "cases_payment_id_key",
        p=payment_id,
    )


def test_two_people_opening_at_once_get_one_case(app_engine, owner_engine, committed):
    with owner_engine.begin() as conn:
        payment_id = add_payment(conn)
    start, results = threading.Barrier(8), []

    def attempt():
        with app_engine.connect() as conn:
            rules = load_rules(conn, NOW)
            conn.commit()
            start.wait()
            with conn.begin():
                results.append(open_case(conn, payment_id, rules, actor="detector", now=NOW))

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 8
    assert len({r.id for r in results}) == 1
    assert sum(r.created for r in results) == 1


def test_duplicate_movement_is_refused(db, case_id):
    add_movement(db, case_id)
    with pytest.raises(IntegrityError, match="movements_(case_id_kind|key)_key"), db.begin_nested():
        add_movement(db, case_id)


def test_a_new_key_for_the_same_movement_is_refused(db, case_id):
    refuse(db, ADD_MOVEMENT, "movements_key_check", c=case_id, k="REVERSAL", key="new", a=200_000)


def test_reversal_must_equal_the_payment(db, case_id):
    with pytest.raises(DBAPIError, match="must equal the payment"), db.begin_nested():
        add_movement(db, case_id, amount=200_001)


def test_confirmed_needs_the_banks_proof(db, case_id):
    add_movement(db, case_id)
    refuse(db, "UPDATE movements SET status = 'CONFIRMED'", "movements_proof_check")


def test_confirmed_is_final(db, case_id):
    add_movement(db, case_id)
    db.execute(
        text(
            "UPDATE movements SET status = 'CONFIRMED', bank_reference = 'B1',"
            " bank_completed_at = now()"
        )
    )
    refuse(
        db,
        "UPDATE movements SET status = 'SENT', bank_reference = NULL, bank_completed_at = NULL",
        "already confirmed",
    )


@pytest.mark.parametrize("change", ["amount_paise = 1", "key = 'x'", "first_sent_at = now()"])
def test_what_was_sent_cannot_be_changed(db, case_id, change):
    add_movement(db, case_id)
    refuse(db, f"UPDATE movements SET {change}", "permission denied")


@pytest.mark.parametrize("amount", [0, -5])
def test_payment_amount_must_be_above_zero(owner, amount):
    with pytest.raises(IntegrityError, match="amount_paise"):
        add_payment(owner, amount=amount)


def test_full_phone_number_is_refused(owner):
    refuse(
        owner,
        "INSERT INTO customers (name, phone_masked) VALUES ('A', '9876543210')",
        "phone_masked",
    )


ADD_ONLY = {  # table: a column to try to change
    "audit_events": "actor",
    "ledger_transactions": "event",
    "ledger_entries": "account",
    "rules": "rule_values",
}
CHANGES = ["UPDATE {t} SET {c} = {c}", "DELETE FROM {t}", "TRUNCATE {t} CASCADE"]


@pytest.mark.parametrize("table", ADD_ONLY)
@pytest.mark.parametrize("sql", CHANGES)
def test_application_cannot_change_history(db, case_id, table, sql):
    refuse(db, sql.format(t=table, c=ADD_ONLY[table]), "permission denied")


@pytest.mark.parametrize("table", ADD_ONLY)
@pytest.mark.parametrize("sql", CHANGES)
def test_even_the_owner_is_stopped_from_changing_history(db, case_id, table, sql):
    post(db, case_id, Event.REFUND_DUE, 200_000, now=NOW)
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("RESET ROLE"))
    refuse(db, sql.format(t=table, c=ADD_ONLY[table]), "add only")


def test_application_cannot_delete_anything(db):
    tables = db.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    ).scalars()
    for table in list(tables):
        for right in ("DELETE", "TRUNCATE"):
            allowed = db.execute(
                text("SELECT has_table_privilege('refundsafe_app', :t, :r)"),
                {"t": table, "r": right},
            ).scalar_one()
            assert not allowed, f"{right} on {table}"


def test_only_a_test_database_can_be_rebuilt(settings):
    with pytest.raises(RuntimeError, match="_test"):
        rebuild_database(make_engine(settings.database_url))


def test_rules_with_a_wrong_value_are_refused(owner):
    owner.execute(
        text(
            "INSERT INTO rules SELECT rule_id, 2, CASE rule_id WHEN 'APPROVAL'"
            ' THEN \'{"above_paise": "lots"}\'::jsonb ELSE rule_values END, :at FROM rules'
        ),
        {"at": ist(2027, 1, 1)},
    )
    with pytest.raises(RulesUnavailable, match="lots"):
        load_rules(owner, NOW)
