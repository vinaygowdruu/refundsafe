"""M4 demo: nobody complains, and the failed payments are still found and returned."""

from demo_m3 import START, Demo, running
from sqlalchemy import text

from refundsafe.cases.approvals import NotAllowed, decide_approval
from refundsafe.cases.other_payment import (
    PaymentRefused,
    decide_other_payment,
    propose_other_payment,
)
from refundsafe.cases.review import ReviewRefused, review_case
from refundsafe.detector.detector import Detector
from refundsafe.money.bank_client import BankClient

PAYMENTS = [  # customer, reference, rupees, what the bank knows
    ("Asha", "UPI-ASHA", 2_000, "FAILED"),
    ("Bala", "UPI-BALA", 500, "SUCCEEDED"),
    ("Chitra", "UPI-CHITRA", 15_000, "FAILED"),
    ("Dev", "UPI-DEV", 900, "PENDING"),
    ("Esha", "UPI-ESHA", 1_200, "FAILED"),
]


def add_everyone(demo: Demo) -> dict[str, int]:
    customers = {}
    paid_at = START.replace(day=1)
    with demo.owner.begin() as conn:
        for name, ref, rupees, status in PAYMENTS:
            body = {"transaction_id": ref, "kind": "TRANSFER", "amount_paise": rupees * 100}
            body |= {"status": status, "paid_at": paid_at.isoformat()}
            demo.http.post("/sim/payments", json=body).raise_for_status()
            customers[name] = conn.execute(
                text(
                    "INSERT INTO customers (name, phone_masked)"
                    " VALUES (:name, 'XXXXXX1234') RETURNING id"
                ),
                {"name": name},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO payments (transaction_id, customer_id, kind, amount_paise,"
                    " paid_at, bank_status) VALUES (:ref, :c, 'TRANSFER', :a, :at, 'PENDING')"
                ),
                {"ref": ref, "c": customers[name], "a": rupees * 100, "at": paid_at},
            )
    return customers


def add_user(demo: Demo, name: str, role: str, customer_id: int | None = None) -> int:
    with demo.owner.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO users (username, role, customer_id) VALUES (:n, :r, :c) RETURNING id"
            ),
            {"n": name, "r": role, "c": customer_id},
        ).scalar_one()


def show(demo: Demo) -> dict[str, int]:
    sql = (
        "SELECT cu.name, p.amount_paise, c.id, c.state FROM payments p"
        " JOIN customers cu ON cu.id = p.customer_id LEFT JOIN cases c ON c.payment_id = p.id"
        " ORDER BY cu.id"
    )
    with demo.app.connect() as conn:
        rows = conn.execute(text(sql)).all()
    for row in rows:
        print(f"  {row.name:7} Rs {row.amount_paise // 100:>6,}  {row.state or 'no case needed'}")
    return {row.name: row.id for row in rows}


def main() -> None:
    with running() as demo:
        customers = add_everyone(demo)
        bank = BankClient(demo.http)

        print("\n1. Five payments look unfinished. Nobody has complained.")
        print("   The detector asks the bank about each one:\n")
        Detector(demo.app, bank, clock=lambda: demo.now, sleep=lambda s: None).run_once()
        with demo.app.connect() as conn:
            sql = (
                "SELECT c.id FROM cases c JOIN payments p ON p.id = c.payment_id"
                " WHERE p.transaction_id = 'UPI-ESHA'"
            )
            esha = conn.execute(text(sql)).scalar_one()
        closed = {"fault": "REFUSE", "key": f"rs:{esha}:reversal"}
        demo.http.post("/sim/faults", json=closed).raise_for_status()
        demo.run(demo.worker("worker"))
        cases = show(demo)

        print("\n2. Rs 15,000 is above the limit, so a person must approve it\n")

        def approve(user_id):
            with demo.app.begin() as conn:
                decide_approval(
                    conn, cases["Chitra"], user_id, approved=True, reason="Checked", now=demo.now
                )

        chitra = add_user(demo, "chitra", "APPROVER", customers["Chitra"])
        try:
            approve(chitra)
            raise SystemExit("Self-approval should have been refused")
        except NotAllowed as error:
            print(f"  Chitra approves her own refund   REFUSED: {error}")
        approve(add_user(demo, "ravi", "APPROVER"))
        print("  Ravi approves it                 ACCEPTED")

        print("\n3. Dev's payment was still pending on the deadline, so a person has it\n")
        operator = add_user(demo, "mina", "OPERATIONS")

        def look_again():
            return review_case(
                demo.app, bank, cases["Dev"], operator, reason="Called the bank", now=demo.now
            )

        try:
            look_again()
            raise SystemExit("A pending payment should not be returned")
        except ReviewRefused as error:
            print(f"  Mina looks again                 REFUSED: {error}")
        demo.http.patch("/sim/payments/UPI-DEV", json={"status": "FAILED"}).raise_for_status()
        print(f"  The bank now says it failed      Mina looks again: {look_again()}")

        print("\n4. Esha's account is closed, so the bank refused for good")
        print("   Mina paid her Rs 1,400 by NEFT: Rs 1,200, and Rs 200 for two late days\n")

        def record(rupees):
            with demo.app.begin() as conn:
                propose_other_payment(
                    conn,
                    esha,
                    operator,
                    amount=rupees * 100,
                    reference="NEFT-7781",
                    paid_at=demo.now,
                    reason="Account closed",
                    now=demo.now,
                )

        try:
            record(1_200)
            raise SystemExit("The compensation is missing, so this should have been refused")
        except PaymentRefused as error:
            print(f"  Mina records only Rs 1,200       REFUSED: {error}")
        record(1_400)
        print("  Mina records Rs 1,400            WAITING for a second person")
        tara = add_user(demo, "tara", "APPROVER")
        state = decide_other_payment(
            demo.app, bank, esha, tara, approved=True, reason="On the statement", now=demo.now
        )
        print(f"  Tara agrees                      {state}")

        demo.run(demo.worker("worker"))
        print("\n5. The end\n")
        show(demo)
        paid = demo.bank_paid()
        print("\n  From the bank's own records:")
        for name, ref, *_ in PAYMENTS:
            refunds, extra = paid[(ref, "REVERSAL")], paid[(ref, "CREDIT")]
            print(f"  {name:7} returned {refunds} time(s), late compensation {extra} time(s)")
    print("\nDemo finished.")


if __name__ == "__main__":
    main()
