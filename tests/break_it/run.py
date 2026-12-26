"""Run it: scripts/break_it.sh, or with your own seeds: scripts/break_it.sh 7 8 9"""

import argparse
import random
import time
from dataclasses import dataclass, field

from sqlalchemy import text

from break_it.arena import Arena
from break_it.people import People
from break_it.plan import make_plan
from refundsafe.config import load_settings

RATES = {
    "TIMEOUT_BEFORE": 0.08,
    "TIMEOUT_AFTER": 0.08,
    "TRAVELLING": 0.04,
    "SLOW": 0.08,
    "REFUSE": 0.03,
    "NO_REPLY": 0.15,
}
WORKERS = 4


@dataclass
class Result:
    seed: int
    payments: int
    problems: list[str] = field(default_factory=list)
    numbers: dict[str, int] = field(default_factory=dict)


def run(seed: int, count: int, *, limit: float = 400, calm: bool = False) -> Result:
    result = Result(seed, count)
    plan = make_plan(seed, count)
    rng = random.Random(f"killer {seed}")  # noqa: S311
    with Arena(load_settings()) as arena:
        people = People(arena)
        arena.load(plan)
        if not calm:
            arena.sim(seed=seed, rates=RATES)
        roles = {f"worker{n}": "worker" for n in range(WORKERS)} | {"detector": "detector"}
        death = {"worker": {} if calm else {"die_chance": 0.01}, "detector": {}}
        for slot, role in roles.items():
            arena.start(role, slot, **death[role])

        began = time.time()
        next_kill, cuts, bank_kills, settled = began + 1.5, 0, 0, False
        while True:
            now = time.time()
            if now - began > limit:
                result.problems.append(f"not finished after {limit:.0f} seconds")
                break
            for slot, role in roles.items():
                if arena.processes[slot].poll() is not None:  # it killed itself
                    arena.deaths[role] += 1
                    arena.start(role, slot, **death[role])
            if now >= next_kill and not calm:
                next_kill = now + rng.uniform(0.3, 1.5)
                slot = rng.choice(list(roles))
                arena.kill(slot)  # found and restarted on the next round
                if rng.random() < 0.15:
                    arena.cut_database_connections()
                    cuts += 1
            if not calm and bank_kills < 2 and now - began > 8 * (bank_kills + 1):
                arena.kill("bank")
                arena.deaths["bank"] += 1
                bank_kills += 1
                arena.start_bank()
            if not settled and now - began > 4:
                arena.settle_pending(plan)
                settled = True
            people_busy = people.approve_all()
            if settled and not people_busy and not arena.undetected() and not arena.active():
                break
            time.sleep(0.1)

        chaos_seconds = time.time() - began
        measured = numbers(arena)  # before people finish the rest
        waiting = arena.number("SELECT count(*) FROM cases WHERE state = 'MANUAL_REVIEW'")
        closed_alone = arena.number("SELECT count(*) FROM cases WHERE state = 'CLOSED'")
        result.problems += arena.check(plan, finished=False)

        # The storm is over. People finish the rest, and nothing may stay unfinished.
        arena.sim(seed=None)
        for slot, role in roles.items():
            arena.kill(slot)
            arena.start(role, slot)
        calm = time.time()
        while people.review_all() + people.approve_all() + arena.active():
            if time.time() - calm > 120:
                result.problems.append("people could not finish the remaining cases")
                break
            time.sleep(0.2)
        arena.http.get("/movements/finish-slow-payments")
        result.problems += arena.check(plan, finished=True)
        found = numbers(arena)
        found.pop("recovered")
        result.numbers = found | {
            "recovered by itself": measured["recovered"],
            "closed without a person": closed_alone,
            "sent to a person": waiting,
            "worker deaths": arena.deaths["worker"],
            "detector deaths": arena.deaths["detector"],
            "bank deaths": arena.deaths["bank"],
            "database connections cut": cuts,
            "seconds": round(chaos_seconds),
        }
    return result


def numbers(arena: Arena) -> dict[str, int]:
    with arena.bank_db.connect() as conn:
        one = lambda sql: conn.execute(text(sql)).scalar_one()  # noqa: E731
        found = {
            "bank requests": one("SELECT count(*) FROM bank_calls"),
            "bank requests that failed": one("SELECT count(*) FROM bank_calls WHERE fault <> ''"),
            "payments sent again": one(
                "SELECT count(*) FROM bank_calls WHERE op = 'PAY' AND attempt > 1"
            ),
            "first requests": one("SELECT count(DISTINCT key) FROM bank_calls WHERE op = 'PAY'"),
            # Sent again although an earlier request had already reached the bank's books.
            "needless repeats": one(
                "SELECT count(*) FROM bank_calls b WHERE op = 'PAY' AND EXISTS ("
                " SELECT FROM bank_calls a WHERE a.key = b.key AND a.op = 'PAY' AND a.id < b.id"
                " AND coalesce(a.fault, '') NOT IN ('TIMEOUT_BEFORE', 'TRAVELLING'))"
            ),
            # Paid in the end, although the first request alone was not enough.
            "recovered": one(
                "SELECT count(*) FROM bank_movements m WHERE status = 'COMPLETED'"
                " AND (SELECT count(*) FROM bank_calls c WHERE c.key = m.key) > 1"
            ),
            "refunds paid": one(
                "SELECT count(*) FROM bank_movements WHERE kind = 'REVERSAL'"
                " AND status = 'COMPLETED'"
            ),
            "compensations paid": one(
                "SELECT count(*) FROM bank_movements WHERE kind = 'CREDIT' AND status = 'COMPLETED'"
            ),
        }
    return {"cases": arena.number("SELECT count(*) FROM cases")} | found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seeds", nargs="*", type=int, default=[1, 2, 3, 4, 5])
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--calm", action="store_true", help="nothing goes wrong, to compare")
    options = parser.parse_args()
    failed = False
    for seed in options.seeds:
        print(f"\nSeed {seed}: {options.count} payments", flush=True)
        result = run(seed, options.count, calm=options.calm)
        for name, value in result.numbers.items():
            print(f"  {name:26} {value:>6,}")
        for problem in result.problems[:20]:
            print(f"  PROBLEM: {problem}")
        print(f"  {'PASSED' if not result.problems else 'FAILED'}", flush=True)
        failed = failed or bool(result.problems)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
