"""Decides which requests go wrong. The same seed always gives the same failures."""

import random
from collections.abc import Mapping
from enum import StrEnum

from sqlalchemy import Connection, text


class Op(StrEnum):
    PAY = "PAY"
    STATUS = "STATUS"


class Fault(StrEnum):
    TIMEOUT_BEFORE = "TIMEOUT_BEFORE"  # no payment, no reply
    TIMEOUT_AFTER = "TIMEOUT_AFTER"  # paid, but the reply is lost
    TRAVELLING = "TRAVELLING"  # no reply, and the payment happens later
    SLOW = "SLOW"  # accepted now, completed later
    REFUSE = "REFUSE"  # refused for good
    NO_REPLY = "NO_REPLY"  # a status check that gets no reply


FAULTS = {
    Op.PAY: [f for f in Fault if f is not Fault.NO_REPLY],
    Op.STATUS: [Fault.NO_REPLY],
}


def pick_fault(conn: Connection, op: Op, key: str, seed: int | None, rates: Mapping[str, float]):
    """Record the request and return its fault, or None if all goes well."""
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 1))"), {"k": f"{op}{key}"})
    attempt = conn.execute(
        text("SELECT count(*) + 1 FROM bank_calls WHERE op = :op AND key = :key"),
        {"op": op, "key": key},
    ).scalar_one()
    planned = conn.execute(
        text(
            "DELETE FROM sim_faults WHERE id = (SELECT id FROM sim_faults"
            " WHERE op = :op AND (key IS NULL OR key = :key)"
            " ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING fault"
        ),
        {"op": op, "key": key},
    ).scalar()
    fault = Fault(planned) if planned else _random_fault(op, key, attempt, seed, rates)
    conn.execute(
        text("INSERT INTO bank_calls (op, key, attempt, fault) VALUES (:op, :key, :n, :fault)"),
        {"op": op, "key": key, "n": attempt, "fault": fault},
    )
    return fault


def _random_fault(op, key, attempt, seed, rates) -> Fault | None:
    if seed is None:
        return None
    # The number depends only on the request itself, so the order of requests does not matter.
    number = random.Random(f"{seed}:{op}:{key}:{attempt}").random()  # noqa: S311
    for fault in FAULTS[op]:
        number -= rates.get(fault, 0)
        if number < 0:
            return fault
    return None
