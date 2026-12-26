"""M1 demo: the example from the requirements, then unsafe actions being refused.

Runs in the test database and undoes everything at the end.
"""

from datetime import datetime

from sqlalchemy import text

from refundsafe.cases.states import State
from refundsafe.cases.store import move_case, open_case
from refundsafe.config import load_settings
from refundsafe.db import make_engine, rebuild_database
from refundsafe.money.ledger import Event, balances, post
from refundsafe.rules.engine import INDIA, compensation, days_late
from refundsafe.rules.store import load_rules

PAID = datetime(2027, 1, 1, 10, 0, tzinfo=INDIA)
BACK = datetime(2027, 1, 4, 10, 0, tzinfo=INDIA)


def rupees(paise: int) -> str:
    return f"Rs {paise / 100:,.2f}"


def refused(conn, title, action) -> None:
    try:
        with conn.begin_nested():
            action()
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    except Exception as error:  # the demo shows whatever stopped it
        reason = str(getattr(error, "orig", error)).splitlines()[0]
        print(f"  REFUSED  {title}\n           {reason}")
    else:
        raise SystemExit(f"  NOT REFUSED: {title}")


def main() -> None:
    engine = make_engine(load_settings().test_database_url)
    rebuild_database(engine)
    with engine.connect() as conn:
        payment_id = conn.execute(
            text(
                "WITH c AS (INSERT INTO customers (name, phone_masked)"
                " VALUES ('Asha', 'XXXXXX1234') RETURNING id)"
                " INSERT INTO payments (transaction_id, customer_id, kind, amount_paise, paid_at,"
                " bank_status) SELECT 'UPI1', id, 'TRANSFER', 200000, :at, 'FAILED' FROM c"
                " RETURNING id"
            ),
            {"at": PAID},
        ).scalar_one()
        conn.execute(text("SET LOCAL ROLE refundsafe_app"))

        rules = load_rules(conn, BACK)
        case = open_case(conn, payment_id, rules, actor="demo", now=PAID)
        due = conn.execute(text("SELECT deadline FROM cases")).scalar_one()
        extra = compensation(BACK, due, rules)
        print("\n1. A transfer of Rs 2,000 fails on 1 January and is returned on 4 January")
        print(f"  Deadline      {due:%d %B %Y}")
        print(f"  Days late     {days_late(BACK, due)}")
        print(f"  Compensation  {rupees(extra)}")

        for event, amount in [
            (Event.REFUND_DUE, 200_000),
            (Event.REVERSAL_CONFIRMED, 200_000),
            (Event.COMPENSATION_DUE, extra),
            (Event.COMPENSATION_CONFIRMED, extra),
        ]:
            post(conn, case.id, event, amount, now=BACK)
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        print("\n2. The ledger afterwards (debits minus credits)")
        for account, balance in balances(conn, case.id).items():
            print(f"  {account.replace('_', ' ').capitalize():22}{rupees(balance):>12}")

        def run(sql):
            return lambda: conn.execute(text(sql))

        print("\n3. Unsafe actions")
        refused(
            conn,
            "Open a second case for the same payment",
            run(
                "INSERT INTO cases (reference, payment_id, opened_at)"
                " SELECT 'RS-X', id, now() FROM payments"
            ),
        )
        refused(
            conn,
            "Record the same refund twice",
            lambda: post(conn, case.id, Event.REFUND_DUE, 200_000, now=BACK),
        )
        refused(
            conn,
            "Record money leaving with no matching entry",
            run(
                "WITH t AS (INSERT INTO ledger_transactions (case_id, event, recorded_at)"
                " SELECT id, 'REFUND_CANCELLED', now() FROM cases RETURNING id) SELECT id FROM t"
            ),
        )
        refused(conn, "Edit the history", run("UPDATE audit_events SET actor = 'someone else'"))
        refused(
            conn,
            "Close a case that was never refunded",
            lambda: move_case(
                conn, case.id, State.CLOSED, actor="demo", reason="Skip the steps", now=BACK
            ),
        )
        conn.rollback()
    print("\nDemo finished. Nothing was saved.")


if __name__ == "__main__":
    main()
