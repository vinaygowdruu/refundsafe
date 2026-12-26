"""RefundSafe and the simulated bank together, for tests that move money."""

import threading

from sqlalchemy import text

from conftest import add_payment, ist
from refundsafe.cases.decide import apply_decision
from refundsafe.cases.store import open_case
from refundsafe.money.bank_client import BankClient
from refundsafe.money.ledger import Account, balances
from refundsafe.rules.engine import BankStatus
from refundsafe.rules.store import load_rules
from refundsafe.worker.worker import Worker


class World:
    """RefundSafe, the bank, and a clock that both of them use."""

    def __init__(self, app, owner, bank_engine, http):
        self.app, self.owner, self.bank_engine, self.http = app, owner, bank_engine, http
        self.lock = threading.Lock()
        self.now = ist(2027, 1, 2)
        self.settings(hang_seconds=0, slow_seconds=0)

    def settings(self, **values):
        assert self.http.put("/sim/settings", json=values).status_code == 200

    def set_time(self, moment):
        self.now = moment
        self.settings(clock=moment.isoformat())

    def fault(self, name, op="PAY", times=1):
        for _ in range(times):
            assert self.http.post("/sim/faults", json={"fault": name, "op": op}).status_code == 201

    def payment(self, ref="UPI1", *, bank="FAILED", paid_at=None, amount=200_000):
        """A payment that both sides know. We think it is pending; the bank knows more."""
        paid_at = paid_at or ist(2027, 1, 1)
        body = {"transaction_id": ref, "kind": "TRANSFER", "amount_paise": amount}
        body |= {"status": bank, "paid_at": paid_at.isoformat()}
        assert self.http.post("/sim/payments", json=body).status_code == 201
        with self.owner.begin() as conn:
            return add_payment(conn, ref=ref, paid_at=paid_at, amount=amount, status="PENDING")

    def failed_payment(self, ref="UPI1", *, paid_at=None, amount=200_000):
        """A failed payment with its case ready to be reversed."""
        payment_id = self.payment(ref, paid_at=paid_at, amount=amount)
        with self.app.begin() as conn:
            rules = load_rules(conn, self.now)
            case = open_case(conn, payment_id, rules, actor="detector", now=self.now)
            apply_decision(conn, case.id, BankStatus.FAILED, actor="detector", now=self.now)
        return case.id

    def worker(self, name="w1", at=lambda point: None):
        return Worker(self.app, BankClient(self.http), name=name, clock=lambda: self.now, at=at)

    def run(self, worker=None, limit=100):
        """Work until nothing is left, jumping over the waiting times."""
        worker = worker or self.worker()
        for _ in range(limit):
            if worker.run_once():
                continue
            later = worker.next_time()
            if later is None:
                return
            self.set_time(max(later, self.now))
        raise AssertionError("The worker never finished")

    def row(self, sql, **values):
        with self.app.connect() as conn:
            return conn.execute(text(sql), values).one()

    def state(self, case_id):
        return self.row("SELECT state FROM cases WHERE id = :id", id=case_id).state

    def reason(self, case_id):
        sql = "SELECT reason FROM audit_events WHERE case_id = :id ORDER BY id DESC LIMIT 1"
        return self.row(sql, id=case_id).reason

    def paid(self):
        """What really left the bank: {(payment, kind): [amounts]}."""
        self.http.get("/movements/finish-slow-payments")
        found = {}
        with self.bank_engine.connect() as conn:
            sql = "SELECT * FROM bank_movements WHERE status = 'COMPLETED' ORDER BY id"
            for row in conn.execute(text(sql)):
                found.setdefault((row.transaction_id, row.kind), []).append(row.amount_paise)
        return found

    def calls(self, op):
        with self.bank_engine.connect() as conn:
            sql = text("SELECT count(*) FROM bank_calls WHERE op = :op")
            return conn.execute(sql, {"op": op}).scalar_one()

    def owed(self, case_id):
        with self.app.connect() as conn:
            found = balances(conn, case_id)
        return found[Account.REFUND_OWED], found[Account.COMPENSATION_OWED]

    def check_closed(self, case_id, ref="UPI1", compensation=0):
        assert self.state(case_id) == "CLOSED"
        assert self.owed(case_id) == (0, 0)
        paid = self.paid()
        assert paid[(ref, "REVERSAL")] == [200_000]
        assert paid.get((ref, "CREDIT"), []) == ([compensation] if compensation else [])
