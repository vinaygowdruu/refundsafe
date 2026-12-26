"""M3 demo: the reply is lost, the worker crashes, and the customer still gets one refund.

Uses the two test databases and a real connection to the simulated bank. The clock is
simulated, so nobody has to wait.
"""

import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta

import httpx
import uvicorn
from sqlalchemy import text

from bank_sim.app import create_app
from bank_sim.database import make_engine as make_bank_engine
from bank_sim.database import rebuild_database as rebuild_bank
from refundsafe.cases.decide import apply_decision
from refundsafe.cases.store import open_case
from refundsafe.config import load_settings
from refundsafe.db import make_engine, rebuild_database
from refundsafe.money.bank_client import BankClient
from refundsafe.rules.engine import INDIA, BankStatus
from refundsafe.rules.store import load_rules
from refundsafe.worker.worker import Worker

PAID = datetime(2027, 1, 1, 10, 0, tzinfo=INDIA)
START = datetime(2027, 1, 4, 10, 0, tzinfo=INDIA)


class Crash(BaseException):
    pass


class Demo:
    def __init__(self, http, owner, app, bank_engine):
        self.http, self.owner, self.app, self.bank_engine = http, owner, app, bank_engine
        self.set_time(START)

    def set_time(self, moment):
        self.now = moment
        self.http.put("/sim/settings", json={"clock": moment.isoformat()})

    def add(self, ref: str) -> int:
        body = {"transaction_id": ref, "kind": "TRANSFER", "amount_paise": 200_000}
        body |= {"status": "FAILED", "paid_at": PAID.isoformat()}
        self.http.post("/sim/payments", json=body).raise_for_status()
        with self.owner.begin() as conn:
            payment_id = conn.execute(
                text(
                    "WITH c AS (INSERT INTO customers (name, phone_masked)"
                    " VALUES ('Asha', 'XXXXXX1234') RETURNING id)"
                    " INSERT INTO payments (transaction_id, customer_id, kind, amount_paise,"
                    " paid_at, bank_status) SELECT :ref, id, 'TRANSFER', 200000, :at, 'FAILED'"
                    " FROM c RETURNING id"
                ),
                {"ref": ref, "at": PAID},
            ).scalar_one()
        with self.app.begin() as conn:
            rules = load_rules(conn, self.now)
            case = open_case(conn, payment_id, rules, actor="demo", now=self.now)
            apply_decision(conn, case.id, BankStatus.FAILED, actor="demo", now=self.now)
        return case.id

    def worker(self, name, at=lambda point: None):
        return Worker(self.app, BankClient(self.http), name=name, clock=lambda: self.now, at=at)

    def run(self, worker):
        while True:
            if not worker.run_once():
                later = worker.next_time()
                if later is None:
                    return
                self.set_time(max(later, self.now))

    def bank_paid(self):
        self.http.get("/movements/any")  # lets slow payments finish
        sql = "SELECT transaction_id, kind FROM bank_movements WHERE status = 'COMPLETED'"
        with self.bank_engine.connect() as conn:
            return Counter(tuple(row) for row in conn.execute(text(sql)))


def one_hard_case(demo: Demo) -> None:
    print("\nPart 1. Rs 2,000 failed on 1 January. It is now 4 January, two days late.\n")
    case_id = demo.add("UPI1")
    demo.http.post("/sim/faults", json={"fault": "TIMEOUT_AFTER"}).raise_for_status()

    def crash(point):
        if point == "reversal answered":
            raise Crash

    print("  Worker 1 sends the refund. The bank pays, but its reply is lost.")
    try:
        demo.run(demo.worker("worker 1", at=crash))
    except Crash:
        print("  Worker 1 crashes before it can write anything down.")
    demo.set_time(demo.now + timedelta(seconds=61))
    print("  61 seconds later, worker 2 takes over and asks the bank first.\n")
    demo.run(demo.worker("worker 2"))

    with demo.app.connect() as conn:
        for row in conn.execute(
            text("SELECT * FROM audit_events WHERE case_id = :id ORDER BY id"), {"id": case_id}
        ):
            print(f"  {row.actor:9} {row.to_state:13} {row.reason}")
    paid = demo.bank_paid()
    print("\n  From the bank's own records:")
    print(f"  Rs 2,000 returned        {paid[('UPI1', 'REVERSAL')]} time")
    print(f"  Rs 200 compensation paid {paid[('UPI1', 'CREDIT')]} time")


def many_random_failures(demo: Demo) -> None:
    print(
        "\nPart 2. 60 failed payments. 45% of payment requests and 20% of status checks go wrong."
    )
    print("  This takes about 30 seconds.\n")
    rates = {"TIMEOUT_BEFORE": 0.15, "TIMEOUT_AFTER": 0.15, "SLOW": 0.1, "REFUSE": 0.05}
    rates["NO_REPLY"] = 0.2
    refs = [f"R{n}" for n in range(60)]
    for ref in refs:
        demo.add(ref)
    demo.http.put("/sim/settings", json={"seed": 2027, "rates": rates}).raise_for_status()
    demo.run(demo.worker("worker 3"))
    demo.http.put("/sim/settings", json={"seed": None}).raise_for_status()
    with demo.app.connect() as conn:
        sql = "SELECT c.state FROM cases c JOIN payments p ON p.id = c.payment_id"
        states = Counter(conn.execute(text(sql + " WHERE p.transaction_id LIKE 'R%'")).scalars())
    paid = demo.bank_paid()
    print(f"  Finished by the system   {states['CLOSED']}")
    print(f"  Waiting for a person     {states['MANUAL_REVIEW']}")
    with demo.app.connect() as conn:
        sql = (
            "SELECT DISTINCT ON (e.case_id) e.reason FROM audit_events e"
            " JOIN cases c ON c.id = e.case_id WHERE c.state = 'MANUAL_REVIEW'"
            " ORDER BY e.case_id, e.id DESC"
        )
        for reason, times in Counter(conn.execute(text(sql)).scalars()).most_common():
            print(f"    {times} x {reason}")
    print(f"  Lost                     {60 - states['CLOSED'] - states['MANUAL_REVIEW']}")
    print(f"  Paid twice               {sum(times > 1 for times in paid.values())}")


@contextmanager
def running():
    """Start with empty test databases and a real bank server."""
    settings = load_settings()
    owner = make_engine(settings.test_database_url)
    app = make_engine(settings.test_app_database_url)
    bank_engine = make_bank_engine(settings.bank_test_database_url)
    rebuild_database(owner)
    rebuild_bank(bank_engine)
    server = uvicorn.Server(uvicorn.Config(create_app(bank_engine), port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=0.3) as http:
            http.put("/sim/settings", json={"hang_seconds": 0.5, "slow_seconds": 0.1})
            yield Demo(http, owner, app, bank_engine)
    finally:
        server.should_exit = True
        thread.join()


def main() -> None:
    with running() as demo:
        one_hard_case(demo)
        many_random_failures(demo)
    print("\nDemo finished.")


if __name__ == "__main__":
    main()
