"""Starts the bank, workers and detector as real processes, and kills them."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import asdict

import httpx
from sqlalchemy import text

from bank_sim.database import make_engine as make_bank_engine
from bank_sim.database import rebuild_database as rebuild_bank
from break_it.checker import check
from break_it.plan import START, Planned
from break_it.victim import FastClock
from refundsafe.config import PROJECT, Settings
from refundsafe.db import make_engine, rebuild_database

ACTIVE = "('OPEN', 'READY', 'REVERSING', 'REVERSED', 'COMPENSATING')"


class Arena:
    def __init__(self, settings: Settings, *, speed: float = 60):
        self.settings = settings
        self.owner = make_engine(settings.test_database_url)
        self.app = make_engine(settings.test_app_database_url)
        self.bank_db = make_bank_engine(settings.bank_test_database_url)
        rebuild_database(self.owner)
        rebuild_bank(self.bank_db)
        self.processes: dict[str, subprocess.Popen] = {}
        self.deaths = {"worker": 0, "detector": 0, "bank": 0}
        self._count = 0
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.http = httpx.Client(base_url=self.url, timeout=5)
        self.start_bank()
        self.clock = FastClock(START.isoformat(), time.time(), speed)
        self.sim(
            clock=self.clock.now().isoformat(), clock_speed=speed, hang_seconds=0.4, slow_seconds=5
        )

    def __enter__(self):
        return self

    def __exit__(self, *error):
        for process in self.processes.values():
            process.kill()
            process.wait()
        self.http.close()
        for engine in (self.owner, self.app, self.bank_db):
            engine.dispose()

    def sim(self, **values) -> None:
        self.http.put("/sim/settings", json=values).raise_for_status()

    def _start(self, slot: str, *command: str) -> None:
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(["src", ".", "tests"]),
            "BREAK_IT_PARENT": str(os.getpid()),
        }
        self.processes[slot] = subprocess.Popen(  # noqa: S603
            [sys.executable, *command], cwd=PROJECT, env=env, stdin=subprocess.DEVNULL
        )

    def start_bank(self) -> None:
        self._start("bank", "-m", "break_it.bank", str(self.port))
        for _ in range(200):
            try:
                self.http.get("/health").raise_for_status()
                return
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("The bank did not start")

    def start(self, role: str, slot: str, **death) -> None:
        self._count += 1
        config = {
            "role": role,
            "name": f"{slot}#{self._count}",
            "clock": asdict(self.clock),
            "bank_url": self.url,
            "database_url": self.settings.test_app_database_url + "?application_name=victim",
            **death,
        }
        self._start(slot, "-m", "break_it.victim", json.dumps(config))

    def kill(self, slot: str) -> None:
        """Like pulling the plug: the process gets no chance to clean up."""
        self.processes[slot].send_signal(signal.SIGKILL)
        self.processes[slot].wait()

    def cut_database_connections(self) -> int:
        with self.owner.begin() as conn:
            return conn.execute(
                text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
                    " WHERE application_name = 'victim' AND datname = current_database()"
                )
            ).scalar_one()

    def load(self, plan: list[Planned]) -> None:
        """Give both sides their own record of every payment."""
        with self.owner.begin() as conn:
            customer = conn.execute(
                text(
                    "INSERT INTO customers (name, phone_masked)"
                    " VALUES ('Test', 'XXXXXX0000') RETURNING id"
                )
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO payments (transaction_id, customer_id, kind, amount_paise,"
                    f" paid_at, bank_status) VALUES (:ref, {customer}, :kind, :amount, :paid_at,"
                    " 'PENDING')"
                ),
                [asdict(p) for p in plan],
            )
        with self.bank_db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO bank_payments (transaction_id, kind, amount_paise, status,"
                    " paid_at) VALUES (:ref, :kind, :amount, :first_status, :paid_at)"
                ),
                [asdict(p) for p in plan],
            )

    def settle_pending(self, plan: list[Planned]) -> None:
        changed = [asdict(p) for p in plan if p.first_status != p.last_status]
        if changed:
            sql = "UPDATE bank_payments SET status = :last_status WHERE transaction_id = :ref"
            with self.bank_db.begin() as conn:
                conn.execute(text(sql), changed)

    def check(self, plan: list[Planned], *, finished: bool) -> list[str]:
        with self.owner.connect() as ours, self.bank_db.connect() as bank:
            return check(plan, ours, bank, finished=finished)

    def number(self, sql: str, engine=None) -> int:
        with (engine or self.owner).connect() as conn:
            return conn.execute(text(sql)).scalar_one()

    def undetected(self) -> int:
        """Payments that the bank calls failed and that have no case yet."""
        with self.bank_db.connect() as conn:
            sql = "SELECT transaction_id FROM bank_payments WHERE status = 'FAILED'"
            failed = set(conn.execute(text(sql)).scalars())
        with self.owner.connect() as conn:
            sql = "SELECT p.transaction_id FROM cases c JOIN payments p ON p.id = c.payment_id"
            return len(failed - set(conn.execute(text(sql)).scalars()))

    def active(self) -> int:
        return self.number(f"SELECT count(*) FROM cases WHERE state IN {ACTIVE}")  # noqa: S608
