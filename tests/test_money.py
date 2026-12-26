"""Tasks 3.2 to 3.6: one refund, whatever goes wrong. Uses the real simulated bank."""

import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from bank_sim.app import create_app
from bank_sim.database import make_engine as make_bank_engine
from bank_sim.database import rebuild_database as rebuild_bank
from conftest import add_payment, ist
from refundsafe.cases.decide import apply_decision
from refundsafe.cases.store import open_case
from refundsafe.db import rebuild_database
from refundsafe.money.bank_client import BankClient
from refundsafe.money.ledger import Account, balances
from refundsafe.rules.engine import BankStatus
from refundsafe.rules.store import load_rules
from refundsafe.worker.worker import CRASH_POINTS, Worker


class Crash(BaseException):
    """The process dies. Nothing in the program can catch this."""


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

    def failed_payment(self, ref="UPI1", *, paid_at=None, amount=200_000):
        """A failed payment that both sides know, with its case ready to be reversed."""
        paid_at = paid_at or ist(2027, 1, 1)
        body = {"transaction_id": ref, "kind": "TRANSFER", "amount_paise": amount}
        body |= {"status": "FAILED", "paid_at": paid_at.isoformat()}
        assert self.http.post("/sim/payments", json=body).status_code == 201
        with self.owner.begin() as conn:
            payment_id = add_payment(conn, ref=ref, paid_at=paid_at, amount=amount)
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


@pytest.fixture(scope="module")
def bank_engine(settings):
    engine = make_bank_engine(settings.bank_test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def world(app_engine, owner_engine, bank_engine):
    rebuild_database(owner_engine)
    rebuild_bank(bank_engine)
    with TestClient(create_app(bank_engine)) as http:
        world = World(app_engine, owner_engine, bank_engine, http)
        world.set_time(world.now)
        yield world
    rebuild_database(owner_engine)


LATE = ist(2027, 1, 4)  # two days after the deadline: Rs 200 compensation


# 3.2 Save, call, confirm


def test_refund_on_time(world):
    case_id = world.failed_payment()
    world.run()
    world.check_closed(case_id)
    assert (world.calls("PAY"), world.calls("STATUS")) == (1, 1)  # the 1 is paid() below


def test_late_refund_pays_compensation(world):
    case_id = world.failed_payment()
    world.set_time(LATE)
    world.run()
    world.check_closed(case_id, compensation=20_000)


def test_the_movement_is_saved_before_the_bank_is_called(world):
    case_id = world.failed_payment()
    seen = []

    class Watching(BankClient):
        def send(self, *asked):
            row = world.row("SELECT status, key FROM movements WHERE case_id = :id", id=case_id)
            seen.append(tuple(row))
            return super().send(*asked)

    worker = Worker(world.app, Watching(world.http), name="w1", clock=lambda: world.now)
    world.run(worker)
    assert seen == [("SENT", f"rs:{case_id}:reversal")]


def test_every_step_is_in_the_history(world):
    case_id = world.failed_payment()
    world.set_time(LATE)
    world.run()
    with world.app.connect() as conn:
        steps = conn.execute(
            text("SELECT to_state FROM audit_events WHERE case_id = :id ORDER BY id"),
            {"id": case_id},
        ).scalars()
        assert list(steps) == [
            "OPEN",
            "READY",
            "REVERSING",
            "REVERSED",
            "COMPENSATING",
            "CLOSED",
        ]


# 3.3 Status checks and waiting


def test_t1_bank_pays_but_the_reply_is_lost(world):
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    world.run()
    assert world.calls("PAY") == 1  # we asked, and did not send again
    world.check_closed(case_id)


@pytest.mark.parametrize("fault", ["TIMEOUT_BEFORE", "TRAVELLING", "SLOW"])
def test_other_unclear_replies(world, fault):
    case_id = world.failed_payment()
    world.fault(fault)
    world.run()
    world.check_closed(case_id)


def test_compensation_uses_the_banks_date_not_ours(world):
    """The bank paid on the deadline. We hear about it days later, and owe nothing extra."""
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    worker = world.worker()
    worker.run_once()
    world.set_time(ist(2027, 1, 9))
    world.run(worker)
    world.check_closed(case_id)


def test_waits_get_longer_then_a_person_takes_over(world):
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    world.fault("NO_REPLY", op="STATUS", times=5)
    worker, start, times = world.worker(), world.now, []
    worker.run_once()
    while (later := worker.next_time()) is not None:
        world.set_time(later)
        times.append((later - start).total_seconds())
        assert worker.run_once()
    assert times == [2, 6, 14, 30, 62]  # waits of 2, 4, 8, 16 and 32 seconds
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert "5 checks" in world.reason(case_id)
    assert world.owed(case_id) == (-200_000, 0)  # the books still show it as owed


def test_the_bank_is_not_asked_before_the_wait_is_over(world):
    world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    assert world.worker().run_once() is True
    world.set_time(world.now + timedelta(seconds=1.9))
    assert world.worker("w2").run_once() is False
    assert world.calls("STATUS") == 0
    world.set_time(world.now + timedelta(seconds=0.1))
    assert world.worker("w2").run_once() is True


def test_a_bank_that_never_pays_ends_with_a_person(world):
    """'Not found' and a lost reply, again and again, must not loop for ever."""
    case_id = world.failed_payment()
    world.fault("TIMEOUT_BEFORE", times=20)
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert world.calls("PAY") == 6
    assert world.paid() == {}


def test_refusal_goes_to_a_person(world):
    case_id = world.failed_payment()
    world.fault("REFUSE")
    world.run()
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert "ACCOUNT_CLOSED" in world.reason(case_id)
    assert world.row("SELECT status FROM movements").status == "REFUSED"
    assert world.paid() == {}


def test_payment_the_bank_already_reversed_itself(world):
    case_id = world.failed_payment()
    body = {"key": "by-the-bank", "transaction_id": "UPI1", "amount_paise": 200_000}
    reference = world.http.post("/reversals", json=body).json()["bank_reference"]
    world.run()
    world.check_closed(case_id)
    assert world.row("SELECT bank_reference FROM movements").bank_reference == reference


@pytest.mark.parametrize(("hours", "state"), [(23.9, "CLOSED"), (24, "MANUAL_REVIEW")])
def test_t11_nothing_is_resent_after_24_hours(world, hours, state):
    case_id = world.failed_payment(paid_at=ist(2027, 1, 2))
    world.fault("TIMEOUT_BEFORE")
    worker = world.worker()
    worker.run_once()
    world.set_time(world.now + timedelta(hours=hours))
    world.run(worker)
    assert world.state(case_id) == state
    assert world.calls("PAY") == (2 if state == "CLOSED" else 1)


def test_t11_a_forgotten_compensation_key_is_not_paid_twice(world):
    case_id = world.failed_payment()
    world.settings(forget_after_hours=24)
    world.set_time(LATE)
    calls = []

    def lose_the_compensation_reply(point):
        calls.append(point)
        if calls.count("reversal confirmed") == 1 and point == "reversal confirmed":
            world.fault("TIMEOUT_AFTER")

    worker = world.worker(at=lose_the_compensation_reply)
    worker.run_once()
    assert world.state(case_id) == "COMPENSATING"
    world.set_time(LATE + timedelta(hours=25))
    world.run(worker)
    assert world.paid()[("UPI1", "CREDIT")] == [20_000]
    assert world.state(case_id) == "MANUAL_REVIEW"
    assert "24 hours" in world.reason(case_id)


def test_status_can_still_be_checked_after_24_hours(world):
    case_id = world.failed_payment()
    world.fault("TIMEOUT_AFTER")
    worker = world.worker()
    worker.run_once()
    world.set_time(world.now + timedelta(days=3))
    world.run(worker)
    world.check_closed(case_id)


# 3.4 Compensation through the same path


@pytest.mark.parametrize("fault", ["TIMEOUT_AFTER", "TIMEOUT_BEFORE", "TRAVELLING", "SLOW"])
def test_t5_compensation_is_paid_once(world, fault):
    case_id = world.failed_payment()
    world.set_time(LATE)
    at = {"reversal confirmed": lambda: world.fault(fault)}
    world.run(world.worker(at=lambda point: at.pop(point, lambda: None)()))
    world.check_closed(case_id, compensation=20_000)
    world.run()  # the job runs again
    world.check_closed(case_id, compensation=20_000)


def test_compensation_uses_the_rules_the_case_started_with(world):
    case_id = world.failed_payment()
    with world.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO rules SELECT rule_id, 2, CASE rule_id WHEN 'COMPENSATION'"
                " THEN '{\"paise_per_day\": 1}'::jsonb ELSE rule_values END, :at FROM rules"
            ),
            {"at": ist(2027, 1, 3)},
        )
    world.set_time(LATE)
    world.run()
    world.check_closed(case_id, compensation=20_000)


# 3.5 Many workers


def test_t2_fifty_workers_on_one_case(world):
    case_id = world.failed_payment()
    world.set_time(LATE)
    workers = [world.worker(f"w{n}") for n in range(50)]
    with ThreadPoolExecutor(50) as pool:
        list(pool.map(lambda w: w.run_once(), workers))
    world.run()
    world.check_closed(case_id, compensation=20_000)
    assert world.calls("PAY") == 2


def test_two_workers_share_the_work(world):
    cases = [(world.failed_payment(f"UPI{n}"), f"UPI{n}") for n in range(20)]
    done = Counter()

    def work(name):
        worker = world.worker(name)
        while worker.run_once():
            done[name] += 1

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(work, ["w1", "w2"]))
    for case_id, ref in cases:
        world.check_closed(case_id, ref)
    assert sum(done.values()) == 20
    assert min(done.values()) > 0


@pytest.mark.parametrize("point", ["reversal saved", "reversal answered", "compensation answered"])
def test_worker_that_lost_its_lease_does_no_harm(world, point):
    """w1 freezes for 61 seconds, w2 finishes the case, then w1 wakes up."""
    case_id = world.failed_payment()
    world.set_time(LATE)
    frozen = []

    def freeze(reached):
        if reached == point and not frozen:
            frozen.append(point)
            world.set_time(world.now + timedelta(seconds=61))
            world.run(world.worker("w2"))
            assert world.state(case_id) == "CLOSED"

    world.worker("w1", at=freeze).run_once()
    assert frozen
    world.check_closed(case_id, compensation=20_000)


def test_worker_frozen_for_a_day_does_not_send(world):
    """The key could be forgotten by then, so sending it could pay twice."""
    case_id = world.failed_payment()
    world.settings(forget_after_hours=24)
    world.set_time(LATE)
    frozen = []

    def freeze(reached):
        if reached == "compensation saved" and not frozen:
            frozen.append(reached)
            world.set_time(world.now + timedelta(seconds=61))
            world.run(world.worker("w2"))
            world.set_time(world.now + timedelta(hours=25))

    world.worker("w1", at=freeze).run_once()
    assert frozen
    world.check_closed(case_id, compensation=20_000)


def test_nearest_deadline_goes_first(world):
    later = world.failed_payment("UPI1", paid_at=ist(2027, 1, 2))
    sooner = world.failed_payment("UPI2", paid_at=ist(2027, 1, 1))
    world.worker().run_once()
    assert (world.state(sooner), world.state(later)) == ("CLOSED", "READY")


# 3.6 Restart after a crash


@pytest.mark.parametrize("point", CRASH_POINTS)
@pytest.mark.parametrize("fault", [None, "TIMEOUT_AFTER", "TIMEOUT_BEFORE", "SLOW"])
def test_crash_at_each_point(world, point, fault):
    case_id = world.failed_payment()
    world.set_time(LATE)
    if fault:
        world.fault(fault)
    crashed = []

    def crash(reached):
        if reached == point and not crashed:
            crashed.append(point)
            raise Crash

    with pytest.raises(Crash):
        world.run(world.worker(at=crash))
    assert world.worker("w2").run_once() is False  # the dead worker still holds the case
    world.run(world.worker("w2"))
    world.check_closed(case_id, compensation=20_000)


def test_over_a_real_connection_that_times_out(world, bank_engine):
    import time

    import uvicorn

    case_id = world.failed_payment()
    world.settings(hang_seconds=0.6)
    world.fault("TIMEOUT_AFTER")
    server = uvicorn.Server(uvicorn.Config(create_app(bank_engine), port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=0.3) as http:
        world.run(Worker(world.app, BankClient(http), name="w1", clock=lambda: world.now))
    server.should_exit = True
    thread.join()
    assert world.calls("PAY") == 1
    world.check_closed(case_id)


def test_large_payment_waits_for_approval(world):
    case_id = world.failed_payment(amount=1_000_001)
    assert world.state(case_id) == "AWAITING_APPROVAL"
    world.run()
    assert world.paid() == {}
