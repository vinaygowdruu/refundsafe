"""Starts everything for a demo: the bank, the detector, the worker and the web app.

Each start adds six new payments, with the problems from the design. Press Ctrl+C to stop.
"""

import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from importlib.util import find_spec
from pathlib import Path

import httpx
from sqlalchemy import text

from refundsafe.config import PROJECT, load_settings
from refundsafe.db import make_engine, upgrade
from refundsafe.rules.engine import INDIA

MODEL = Path(
    os.environ.get("REFUNDSAFE_MODEL")
    or Path.home() / ".cache/refundsafe/models/Qwen3-1.7B-Q4_K_M.gguf"
)
WEB, BANK = "http://localhost:8160", "http://127.0.0.1:8161"
USERS = [  # username, role, is also a customer
    ("asha", "CUSTOMER", True),
    ("mina", "OPERATIONS", False),
    ("ravi", "APPROVER", False),
    ("tara", "APPROVER", False),
    ("chitra", "APPROVER", True),
    ("kiran", "AUDITOR", False),
]
PAYMENTS = [  # customer, rupees, kind, days ago, what the bank knows, what goes wrong
    ("Asha", 2_000, "TRANSFER", 4, "FAILED", "TIMEOUT_AFTER"),
    ("Asha", 640, "MERCHANT", 2, "FAILED", None),
    ("Bala", 500, "TRANSFER", 2, "SUCCEEDED", None),
    ("Chitra", 15_000, "TRANSFER", 3, "FAILED", None),
    ("Dev", 900, "TRANSFER", 2, "PENDING", None),
    ("Esha", 1_200, "TRANSFER", 3, "FAILED", "REFUSE"),
]
SETTLE_AFTER = 120  # seconds until the bank decides about Dev's payment


def start(module: str, *arguments: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(["src", "."])}
    return subprocess.Popen([sys.executable, "-m", module, *arguments], cwd=PROJECT, env=env)  # noqa: S603


def wait_for(url: str, process: subprocess.Popen, seconds: int = 15) -> None:
    for _ in range(seconds * 10):
        if process.poll() is not None:
            break
        try:
            httpx.get(url, trust_env=False).raise_for_status()
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise SystemExit(f"{url} did not start")


def add_people(owner) -> dict[str, int]:
    customers = {}
    with owner.begin() as conn:
        for name in ["Asha", "Bala", "Chitra", "Dev", "Esha"]:
            found = conn.execute(
                text("SELECT id FROM customers WHERE name = :n ORDER BY id LIMIT 1"), {"n": name}
            ).scalar()
            customers[name] = (
                found
                or conn.execute(
                    text(
                        "INSERT INTO customers (name, phone_masked)"
                        " VALUES (:n, 'XXXXXX1234') RETURNING id"
                    ),
                    {"n": name},
                ).scalar_one()
            )
        for username, role, is_customer in USERS:
            conn.execute(
                text(
                    "INSERT INTO users (username, role, customer_id) VALUES (:u, :r, :c)"
                    " ON CONFLICT (username) DO NOTHING"
                ),
                {
                    "u": username,
                    "r": role,
                    "c": customers[username.capitalize()] if is_customer else None,
                },
            )
    return customers


def add_payments(owner, bank: httpx.Client, customers: dict[str, int]) -> list[str]:
    now = datetime.now(INDIA)
    refs = []
    for number, (name, rupees, kind, days, status, _) in enumerate(PAYMENTS, 1):
        ref = f"UPI-{now:%y%m%d%H%M%S}-{number}"
        paid_at = now - timedelta(days=days)
        body = {"transaction_id": ref, "kind": kind, "amount_paise": rupees * 100}
        body |= {"status": status, "paid_at": paid_at.isoformat()}
        bank.post("/sim/payments", json=body).raise_for_status()
        with owner.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO payments (transaction_id, customer_id, kind, amount_paise,"
                    " paid_at, bank_status) VALUES (:ref, :c, :kind, :a, :at, 'PENDING')"
                ),
                {"ref": ref, "c": customers[name], "kind": kind, "a": rupees * 100, "at": paid_at},
            )
        refs.append(ref)
    return refs


def plan_problems(owner, bank: httpx.Client, refs: list[str]) -> None:
    """Wait until the detector has opened the cases, then choose what goes wrong."""
    for ref, payment in zip(refs, PAYMENTS, strict=True):
        if payment[-1] is None:
            continue
        for _ in range(100):
            with owner.connect() as conn:
                case_id = conn.execute(
                    text(
                        "SELECT c.id FROM cases c JOIN payments p ON p.id = c.payment_id"
                        " WHERE p.transaction_id = :ref"
                    ),
                    {"ref": ref},
                ).scalar()
            if case_id:
                break
            time.sleep(0.1)
        body = {"fault": payment[-1], "key": f"rs:{case_id}:reversal"}
        bank.post("/sim/faults", json=body).raise_for_status()


def start_model() -> subprocess.Popen | None:
    """The model is optional. Without it, messages go to a person."""
    if not MODEL.exists() or find_spec("llama_cpp") is None:
        print("The AI model is not installed, so customer messages go to a person.")
        return None
    print("Loading the AI model.", flush=True)
    model = start("model_server", str(MODEL))
    try:
        wait_for("http://127.0.0.1:8162/health", model, seconds=120)
    except SystemExit:
        print("The AI model did not start, so customer messages go to a person.")
    return model


def main() -> None:
    for port in (8160, 8161, 8162):
        with socket.socket() as test:
            if test.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(
                    f"Port {port} is already in use. Is RefundSafe running in another window?"
                )
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    owner = make_engine(load_settings().database_url)
    upgrade(owner)
    processes, model = [], None
    try:
        model = start_model()
        processes.append(start("bank_sim"))
        wait_for(f"{BANK}/health", processes[-1])
        with httpx.Client(base_url=BANK, trust_env=False) as bank:
            bank.put("/sim/settings", json={"hang_seconds": 7}).raise_for_status()
            refs = add_payments(owner, bank, add_people(owner))
            processes.append(start("refundsafe.detector"))
            plan_problems(owner, bank, refs)
            processes.append(start("refundsafe.api"))
            wait_for("http://127.0.0.1:8160/health", processes[-1])
            processes.append(start("refundsafe.worker"))
            print(f"\nRefundSafe is running. Open {WEB} in your browser.")
            print("Press Ctrl+C here to stop it.\n", flush=True)
            began, settled = time.time(), False
            while all(process.poll() is None for process in processes):
                time.sleep(0.5)
                if not settled and time.time() - began > SETTLE_AFTER:
                    body = {"status": "FAILED"}
                    bank.patch(f"/sim/payments/{refs[4]}", json=body).raise_for_status()
                    print("The bank now says that Dev's payment failed. Mina can look again.")
                    settled = True
        raise SystemExit("One of the programs stopped, so everything was stopped")
    except KeyboardInterrupt:
        print("\nStopped")
    finally:
        started = [*processes, model] if model else processes
        for process in started:
            process.terminate()
        for process in started:
            process.wait()


if __name__ == "__main__":
    main()
