"""M2: the simulated bank pays once, and fails only when told to."""

import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import text

from bank_sim.app import create_app
from bank_sim.database import make_engine, rebuild_database
from conftest import ist


@pytest.fixture
def bank(bank_engine):
    rebuild_database(bank_engine)
    with TestClient(create_app(bank_engine)) as client:
        client.put("/sim/settings", json={"hang_seconds": 0, "slow_seconds": 0.2})
        for ref, status in [("UPI1", "FAILED"), ("UPI2", "PENDING"), ("UPI3", "SUCCEEDED")]:
            add_payment(client, ref, status=status)
        yield client


def add_payment(client, ref, *, status="FAILED", amount=200_000):
    body = {
        "transaction_id": ref,
        "kind": "TRANSFER",
        "amount_paise": amount,
        "status": status,
        "paid_at": ist(2027, 1, 1).isoformat(),
    }
    assert client.post("/sim/payments", json=body).status_code == 201


def reverse(client, key="k1", ref="UPI1", amount=200_000):
    body = {"key": key, "transaction_id": ref, "amount_paise": amount}
    return client.post("/reversals", json=body)


def credit(client, key="c1", ref="UPI1", amount=20_000):
    body = {"key": key, "transaction_id": ref, "amount_paise": amount}
    return client.post("/credits", json=body)


def fault(client, name, op="PAY", key=None):
    body = {"fault": name, "op": op, "key": key}
    assert client.post("/sim/faults", json=body).status_code == 201


def paid(engine):
    """What really left the bank, read from its own database."""
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT key, amount_paise FROM bank_movements WHERE status = 'COMPLETED'")
        ).all()


# 2.1 Each call works on its own


@pytest.mark.parametrize(
    ("ref", "status"), [("UPI1", "FAILED"), ("UPI2", "PENDING"), ("UPI3", "SUCCEEDED")]
)
def test_payment_status(bank, ref, status):
    assert bank.get(f"/payments/{ref}").json()["status"] == status


def test_unknown_payment_and_movement(bank):
    assert bank.get("/payments/NOPE").status_code == 404
    assert bank.get("/movements/nope").status_code == 404
    assert reverse(bank, ref="NOPE").status_code == 404


def test_reversal_and_status_agree(bank, bank_engine):
    reply = reverse(bank)
    assert reply.status_code == 200
    assert reply.json()["status"] == "COMPLETED"
    assert reply.json()["bank_reference"]
    assert bank.get("/movements/k1").json() == reply.json()
    assert paid(bank_engine) == [("k1", 200_000)]


def test_bank_uses_its_own_clock(bank):
    bank.put("/sim/settings", json={"clock": ist(2027, 1, 4).isoformat()})
    assert reverse(bank).json()["completed_at"].startswith("2027-01-04T06:30:00")


# 2.2 Keys


def test_same_key_pays_once(bank, bank_engine):
    replies = [reverse(bank).json() for _ in range(3)]
    assert replies[0] == replies[1] == replies[2]
    assert len(paid(bank_engine)) == 1


@pytest.mark.parametrize("send", [reverse, credit])
def test_same_key_50_times_at_once_pays_once(bank, bank_engine, send):
    with ThreadPoolExecutor(50) as pool:
        replies = list(pool.map(lambda _: send(bank), range(50)))
    assert {r.status_code for r in replies} == {200}
    assert len({r.json()["bank_reference"] for r in replies}) == 1
    assert len(paid(bank_engine)) == 1


@pytest.mark.parametrize("change", [{"amount": 199_999}, {"ref": "UPI2"}])
def test_same_key_with_other_details_is_refused(bank, bank_engine, change):
    reverse(bank)
    reply = reverse(bank, **change)
    assert (reply.status_code, reply.json()["detail"]["code"]) == (409, "KEY_REUSED")
    assert len(paid(bank_engine)) == 1


def test_reversal_key_cannot_be_used_for_a_credit(bank):
    reverse(bank)
    assert credit(bank, key="k1", amount=200_000).status_code == 409


def test_second_reversal_with_another_key_returns_the_first(bank, bank_engine):
    first = reverse(bank).json()
    reply = reverse(bank, key="k2")
    assert (reply.status_code, reply.json()["detail"]["code"]) == (409, "ALREADY_REVERSED")
    assert reply.json()["detail"]["existing"] == first
    assert len(paid(bank_engine)) == 1


def test_two_keys_at_once_reverse_once(bank, bank_engine):
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda n: reverse(bank, key=f"k{n}"), range(20)))
    assert Counter(r.status_code for r in replies) == {200: 1, 409: 19}
    assert len(paid(bank_engine)) == 1


@pytest.mark.parametrize(
    ("ref", "amount", "reason"),
    [
        ("UPI2", 200_000, "PAYMENT_NOT_FAILED"),
        ("UPI3", 200_000, "PAYMENT_NOT_FAILED"),
        ("UPI1", 199_999, "WRONG_AMOUNT"),
    ],
)
def test_wrong_reversal_is_refused(bank, bank_engine, ref, amount, reason):
    reply = reverse(bank, ref=ref, amount=amount).json()
    assert (reply["status"], reply["reason"]) == ("REFUSED", reason)
    assert paid(bank_engine) == []


@pytest.mark.parametrize("amount", [0, -1, 1.5, "100", True])
def test_amount_must_be_whole_paise(bank, amount):
    assert credit(bank, amount=amount).status_code == 422


# 2.3 Failures


def test_timeout_before_paying(bank, bank_engine):
    fault(bank, "TIMEOUT_BEFORE")
    assert reverse(bank).status_code == 504
    assert bank.get("/movements/k1").status_code == 404
    assert paid(bank_engine) == []
    assert reverse(bank).json()["status"] == "COMPLETED"  # the fault is used up


def test_timeout_after_paying(bank, bank_engine):
    fault(bank, "TIMEOUT_AFTER")
    assert reverse(bank).status_code == 504
    assert bank.get("/movements/k1").json()["status"] == "COMPLETED"
    assert len(paid(bank_engine)) == 1


def test_refusal_is_final(bank, bank_engine):
    fault(bank, "REFUSE")
    first = reverse(bank).json()
    assert (first["status"], first["reason"]) == ("REFUSED", "ACCOUNT_CLOSED")
    assert reverse(bank).json() == first
    assert paid(bank_engine) == []


def test_slow_payment_completes_later(bank, bank_engine):
    fault(bank, "SLOW")
    reply = reverse(bank)
    assert (reply.status_code, reply.json()["status"]) == (202, "IN_PROGRESS")
    assert "bank_reference" not in reply.json()
    assert reverse(bank).json()["status"] == "IN_PROGRESS"
    assert reverse(bank, key="k2").status_code == 409  # still counts as this payment's reversal
    time.sleep(0.25)
    assert bank.get("/movements/k1").json()["status"] == "COMPLETED"
    assert len(paid(bank_engine)) == 1


def test_status_check_can_get_no_reply(bank):
    reverse(bank)
    fault(bank, "NO_REPLY", op="STATUS")
    assert bank.get("/movements/k1").status_code == 504
    assert bank.get("/movements/k1").status_code == 200


def test_payment_can_stay_pending_then_settle(bank):
    assert bank.get("/payments/UPI2").json()["status"] == "PENDING"
    assert bank.patch("/sim/payments/UPI2", json={"status": "FAILED"}).status_code == 200
    assert bank.get("/payments/UPI2").json()["status"] == "FAILED"


def test_fault_can_wait_for_one_key(bank):
    fault(bank, "REFUSE", key="c2")
    assert credit(bank, key="c1").json()["status"] == "COMPLETED"
    assert credit(bank, key="c2").json()["status"] == "REFUSED"


def test_forgotten_key_pays_a_credit_twice(bank, bank_engine):
    """Why RefundSafe must not resend after 24 hours (design, section 4)."""
    bank.put("/sim/settings", json={"clock": ist(2027, 1, 4).isoformat(), "forget_after_hours": 24})
    credit(bank)
    reverse(bank)
    bank.put("/sim/settings", json={"clock": ist(2027, 1, 5, 13).isoformat()})
    assert bank.get("/movements/c1").status_code == 404
    assert credit(bank).json()["status"] == "COMPLETED"
    assert reverse(bank).status_code == 409  # a reversal still has its second protection
    assert Counter(key for key, _ in paid(bank_engine)) == {"c1": 2, "k1": 1}


RATES = {"TIMEOUT_BEFORE": 0.2, "TIMEOUT_AFTER": 0.2, "REFUSE": 0.1, "SLOW": 0.1}


def random_run(bank_engine, seed, order):
    rebuild_database(bank_engine)
    with TestClient(create_app(bank_engine)) as client:
        settings = {"hang_seconds": 0, "slow_seconds": 0, "seed": seed, "rates": RATES}
        client.put("/sim/settings", json=settings)
        for n in order:
            add_payment(client, f"R{n}")
            for _ in range(2):
                reverse(client, key=f"r{n}", ref=f"R{n}")
    with bank_engine.connect() as conn:
        rows = conn.execute(text("SELECT key, attempt, fault FROM bank_calls WHERE op = 'PAY'"))
        return {(row.key, row.attempt): row.fault for row in rows}


def test_random_failures_repeat_with_the_same_seed(bank_engine):
    first = random_run(bank_engine, 7, range(60))
    assert random_run(bank_engine, 7, reversed(range(60))) == first  # order does not matter
    assert random_run(bank_engine, 8, range(60)) != first
    assert set(first.values()) == {*RATES, None}


@pytest.mark.parametrize("rates", [{"NOPE": 0.1}, {"SLOW": -0.1}, {"SLOW": 0.6, "REFUSE": 0.6}])
def test_wrong_rates_are_refused(bank, rates):
    assert bank.put("/sim/settings", json={"seed": 1, "rates": rates}).status_code == 422


@pytest.mark.parametrize(("name", "op"), [("NOPE", "PAY"), ("SLOW", "STATUS"), ("NO_REPLY", "PAY")])
def test_wrong_fault_is_refused(bank, name, op):
    assert bank.post("/sim/faults", json={"fault": name, "op": op}).status_code == 422


# Over a real connection


@pytest.fixture
def live_bank(bank, bank_engine):
    bank.put("/sim/settings", json={"hang_seconds": 1})
    server = uvicorn.Server(uvicorn.Config(create_app(bank_engine), port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=0.4) as client:
        yield client
    server.should_exit = True
    thread.join()


def test_lost_reply_over_a_real_connection(live_bank, bank_engine):
    fault(live_bank, "TIMEOUT_AFTER")
    with pytest.raises(httpx.ReadTimeout):
        reverse(live_bank)
    assert live_bank.get("/movements/k1").json()["status"] == "COMPLETED"
    assert reverse(live_bank).status_code == 200
    assert len(paid(bank_engine)) == 1


def test_not_found_can_be_wrong(live_bank, bank_engine):
    """The request is still travelling when we ask, so 'not found' proves nothing."""
    fault(live_bank, "TRAVELLING")
    with pytest.raises(httpx.ReadTimeout):
        reverse(live_bank)
    assert live_bank.get("/movements/k1").status_code == 404
    assert reverse(live_bank).status_code == 200  # sent again, with the same key
    time.sleep(1)  # the first request arrives now
    assert len(paid(bank_engine)) == 1


def test_only_a_test_bank_can_be_rebuilt(settings):
    with pytest.raises(RuntimeError, match="_test"):
        rebuild_database(make_engine(settings.bank_database_url))


def test_bank_code_does_not_use_refundsafe_code():
    from pathlib import Path

    import bank_sim

    for file in Path(bank_sim.__file__).parent.glob("*.py"):
        if file.name != "__main__.py":  # the launcher reads the shared .env file
            assert "refundsafe" not in file.read_text(encoding="utf-8").lower(), file.name


def test_bank_clock_can_run_fast(bank):
    bank.put("/sim/settings", json={"clock": ist(2027, 1, 4).isoformat(), "clock_speed": 3600})
    time.sleep(0.5)  # half an hour for the bank
    completed = reverse(bank).json()["completed_at"]
    assert "2027-01-04T07:00" <= completed < "2027-01-04T08:30"
