"""M2 demo: the bank pays, its reply is lost, and the same key keeps us safe.

Runs a real bank server with the bank's test database.
"""

import threading
import time

import httpx
import uvicorn
from sqlalchemy import text

from bank_sim.app import create_app
from bank_sim.database import make_engine, rebuild_database
from refundsafe.config import load_settings


def main() -> None:
    engine = make_engine(load_settings().bank_test_database_url)
    rebuild_database(engine)
    server = uvicorn.Server(uvicorn.Config(create_app(engine), port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=1) as bank:
            show(bank, engine)
    finally:
        server.should_exit = True
        thread.join()


def show(bank: httpx.Client, engine) -> None:
    def times_paid(kind: str) -> int:
        with engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT count(*) FROM bank_movements WHERE status = 'COMPLETED' AND kind = :k"
                ),
                {"k": kind},
            ).scalar_one()

    bank.post(
        "/sim/payments",
        json={
            "transaction_id": "UPI1",
            "kind": "TRANSFER",
            "amount_paise": 200_000,
            "status": "FAILED",
            "paid_at": "2027-01-01T10:00:00+05:30",
        },
    )
    bank.put("/sim/settings", json={"hang_seconds": 2, "clock": "2027-01-04T10:00:00+05:30"})
    refund = {"key": "rs:1:reversal", "transaction_id": "UPI1", "amount_paise": 200_000}

    print("\n1. Ask the bank to return Rs 2,000. It pays, then its reply is lost")
    bank.post("/sim/faults", json={"fault": "TIMEOUT_AFTER"})
    try:
        bank.post("/reversals", json=refund)
        raise SystemExit("  The reply should have been lost")
    except httpx.ReadTimeout:
        print("  We hear       nothing for 1 second, so we do not know if it paid")

    print("\n2. Ask what happened to that key")
    print(f"  Bank says     {bank.get('/movements/rs:1:reversal').json()['status']}")

    print("\n3. Send the same request 5 more times, with the same key")
    replies = [bank.post("/reversals", json=refund).json() for _ in range(5)]
    print(
        f"  Bank replies  the same reference {len(replies)} times: {replies[0]['bank_reference']}"
    )

    print("\n4. Try a new key for the same payment")
    reply = bank.post("/reversals", json={**refund, "key": "another-key"})
    print(f"  Bank says     {reply.json()['detail']['code']}")
    print(f"\n  Times the bank really paid: {times_paid('REVERSAL')}")

    print("\n5. The danger: compensation, when the bank forgets keys after 24 hours")
    extra = {"key": "rs:1:compensation", "transaction_id": "UPI1", "amount_paise": 20_000}
    bank.put("/sim/settings", json={"forget_after_hours": 24})
    bank.post("/credits", json=extra)
    bank.put("/sim/settings", json={"clock": "2027-01-05T11:00:00+05:30"})
    bank.post("/credits", json=extra)
    print("  Same key sent again 25 hours later")
    print(f"  Times the bank really paid: {times_paid('CREDIT')}")
    print("  This is why RefundSafe will refuse to resend after 24 hours (built in M3)")
    print("\nDemo finished.")


if __name__ == "__main__":
    main()
