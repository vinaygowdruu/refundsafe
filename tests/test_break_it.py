"""M5: real processes are killed, and the checker that judges them is tested too."""

import os
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from break_it.arena import Arena
from break_it.checker import check
from break_it.people import People
from break_it.plan import START, Planned, make_plan
from break_it.run import run
from refundsafe.config import PROJECT
from refundsafe.db import rebuild_database
from refundsafe.worker.worker import CRASH_POINTS


def wait_until(condition, seconds=20):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "It took too long"
        time.sleep(0.05)


@pytest.fixture(scope="module", autouse=True)
def leave_nothing_behind(owner_engine):
    yield
    rebuild_database(owner_engine)


# 5.2 Generator


def test_same_seed_same_payments():
    assert make_plan(1, 1000) == make_plan(1, 1000)
    assert make_plan(1, 1000) != make_plan(2, 1000)


def test_plan_covers_every_kind_of_payment():
    plan = make_plan(1, 1000)
    assert len({p.ref for p in plan}) == 1000
    assert {p.kind for p in plan} == {"TRANSFER", "MERCHANT"}
    assert len(Counter((p.first_status, p.last_status) for p in plan)) == 5
    assert {1_000_000, 1_000_001} <= {p.amount for p in plan}


# 5.1 A real process dies at each crash point


@pytest.fixture(scope="module")
def arena(settings, owner_engine):
    with Arena(settings) as arena:
        arena.start("detector", "detector")
        yield arena


@pytest.mark.parametrize("point", CRASH_POINTS)
def test_t3_killed_at_each_point(arena, point):
    late = START - timedelta(days=9)  # so that compensation is due too
    plan = [Planned(f"DIE-{point}", "TRANSFER", 200_000, late, "FAILED", "FAILED")]
    arena.load(plan)
    wait_until(lambda: arena.undetected() == 0)
    arena.start("worker", "victim", die_at=point)
    wait_until(lambda: arena.processes["victim"].poll() is not None)
    assert arena.processes["victim"].returncode == -signal.SIGKILL
    arena.start("worker", "next")
    wait_until(lambda: arena.active() == 0)
    arena.kill("next")
    problems = [p for p in arena.check(plan, finished=True) if "nobody planned" not in p]
    assert problems == []


def test_processes_stop_when_the_run_is_interrupted(settings, owner_engine):
    code = (
        "import time; from break_it.arena import Arena;"
        " from refundsafe.config import load_settings;"
        " a = Arena(load_settings()); a.start('worker', 'w');"
        " print(*(p.pid for p in a.processes.values()), flush=True); time.sleep(60)"
    )
    env = {**os.environ, "PYTHONPATH": "src:.:tests"}
    parent = subprocess.Popen(
        [sys.executable, "-c", code], cwd=PROJECT, env=env, stdout=subprocess.PIPE, text=True
    )
    children = [int(pid) for pid in parent.stdout.readline().split()]
    assert len(children) == 2
    parent.kill()
    parent.wait()
    parent.stdout.close()

    def running(pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            return False
        return state != "Z"

    wait_until(lambda: not any(running(pid) for pid in children), 10)


# 5.4 The checker must catch every mistake that we plant


@pytest.fixture(scope="module")
def done(settings, owner_engine):
    """A finished run with no crashes, to plant mistakes in."""
    plan = make_plan(3, 80)
    with Arena(settings) as arena:
        people = People(arena)
        arena.load(plan)
        arena.settle_pending(plan)
        arena.sim(seed=3, rates={"REFUSE": 0.1})
        arena.start("detector", "detector")
        for n in range(2):
            arena.start("worker", f"worker{n}")
        wait_until(lambda: arena.undetected() == 0, 40)
        wait_until(
            lambda: people.approve_all() + people.review_all() + arena.active() == 0, seconds=60
        )
        for slot in ("detector", "worker0", "worker1"):
            arena.kill(slot)
        yield arena, plan


def test_checker_accepts_a_correct_run(done):
    arena, plan = done
    assert arena.check(plan, finished=True) == []
    states = "SELECT count(DISTINCT state) FROM cases WHERE state IN ('CLOSED', 'PAID_ANOTHER_WAY')"
    assert arena.number(states) == 2


PAID = "SELECT id FROM bank_movements WHERE status = 'COMPLETED' AND kind = "
COPY = (
    "INSERT INTO bank_movements (key, kind, transaction_id, amount_paise, status,"
    " bank_reference, completed_at, received_at) SELECT 'planted', kind, transaction_id,"
    " amount_paise, status, 'PLANTED', completed_at, received_at FROM bank_movements"
)
CLOSED = "SELECT id FROM cases WHERE state = 'CLOSED' ORDER BY id LIMIT 1"
FREE = "ALTER TABLE {} DISABLE TRIGGER USER"

MISTAKES = {  # name: (whose database, what we change, what the checker must say)
    "refund paid twice": (
        "bank",
        [
            "DROP INDEX one_reversal_per_payment",
            f"{COPY} WHERE id = ({PAID}'REVERSAL' LIMIT 1)",
        ],
        "returned 2 times",
    ),
    "compensation paid twice": (
        "bank",
        [f"{COPY} WHERE id = ({PAID}'CREDIT' LIMIT 1)"],
        "compensated 2 times",
    ),
    "one paisa too much": (
        "bank",
        [
            "UPDATE bank_movements SET amount_paise = amount_paise + 1"
            f" WHERE id = ({PAID}'REVERSAL' LIMIT 1)"
        ],
        "wrong amount was returned",
    ),
    "one day of compensation too much": (
        "bank",
        [
            "UPDATE bank_movements SET amount_paise = amount_paise + 10000"
            f" WHERE id = ({PAID}'CREDIT' LIMIT 1)"
        ],
        "wrong compensation",
    ),
    "compensation never paid": (
        "bank",
        [f"DELETE FROM bank_movements WHERE id = ({PAID}'CREDIT' LIMIT 1)"],
        "closed without its compensation",
    ),
    "refund never paid": (
        "bank",
        [f"DELETE FROM bank_movements WHERE id = ({PAID}'REVERSAL' ORDER BY id LIMIT 1)"],
        "money was never returned",
    ),
    "money for a successful payment": (
        "bank",
        [
            "INSERT INTO bank_movements (key, kind, transaction_id, amount_paise, status,"
            " bank_reference, completed_at, received_at) SELECT 'x', 'REVERSAL', transaction_id,"
            " amount_paise, 'COMPLETED', 'X', now(), now() FROM bank_payments"
            " WHERE status = 'SUCCEEDED' LIMIT 1"
        ],
        "although the payment succeeded",
    ),
    "other reference at the bank": (
        "bank",
        [f"UPDATE bank_movements SET bank_reference = 'X' WHERE id = ({PAID}'REVERSAL' LIMIT 1)"],
        "another reference",
    ),
    "ledger out of balance": (
        "ours",
        [
            FREE.format("ledger_entries"),
            "UPDATE ledger_entries SET debit_paise = debit_paise + 1 WHERE id ="
            " (SELECT id FROM ledger_entries WHERE debit_paise > 0 LIMIT 1)",
        ],
        "does not balance",
    ),
    "refund missing from the ledger": (
        "ours",
        [
            FREE.format("ledger_entries"),
            FREE.format("ledger_transactions"),
            "DELETE FROM ledger_entries WHERE transaction_id IN (SELECT id FROM"
            f" ledger_transactions WHERE case_id = ({CLOSED}) AND event = 'REVERSAL_CONFIRMED')",
            f"DELETE FROM ledger_transactions WHERE case_id = ({CLOSED})"
            " AND event = 'REVERSAL_CONFIRMED'",
        ],
        "ended with REFUND_OWED",
    ),
    "case still open": (
        "ours",
        [f"UPDATE cases SET state = 'REVERSING' WHERE id = ({CLOSED})"],
        "instead of CLOSED",
    ),
    "step missing from the history": (
        "ours",
        [
            FREE.format("audit_events"),
            f"DELETE FROM audit_events WHERE case_id = ({CLOSED}) AND to_state = 'REVERSING'",
        ],
        "history jumps",
    ),
    "paid another way without approval": (
        "ours",
        [
            FREE.format("other_payments"),
            "UPDATE other_payments SET status = 'PROPOSED', decided_by = NULL, decided_at = NULL"
            " WHERE id = (SELECT id FROM other_payments LIMIT 1)",
        ],
        "without an approved payment",
    ),
}


@pytest.mark.parametrize("name", MISTAKES)
def test_checker_catches(done, name):
    arena, plan = done
    whose, changes, expected = MISTAKES[name]
    with arena.owner.connect() as ours, arena.bank_db.connect() as bank:
        for sql in changes:
            changed = (ours if whose == "ours" else bank).execute(text(sql))
            assert changed.rowcount != 0, "Nothing was planted"
        problems = check(plan, ours, bank, finished=True)
        ours.rollback()
        bank.rollback()
    assert any(expected in p for p in problems), problems


def test_checker_catches_a_lost_payment(done):
    arena, plan = done
    missing = Planned("NEVER-SEEN", "TRANSFER", 100, START, "FAILED", "FAILED")
    assert arena.check([*plan, missing], finished=True) == [
        "NEVER-SEEN: lost: it failed, and nobody noticed"
    ]


def test_checker_does_not_use_the_code_it_checks():
    import break_it.checker as checker

    source = Path(checker.__file__).read_text(encoding="utf-8")
    assert "import refundsafe" not in source
    assert "from refundsafe" not in source
    assert "bank_sim" not in source


# 5.3 and 5.5 A small run here. scripts/break_it.sh does the full one


def test_t10_small_break_it_run(settings, owner_engine):
    result = run(11, 60, limit=120)
    assert result.problems == []
    assert result.numbers["worker deaths"] + result.numbers["detector deaths"] > 0
