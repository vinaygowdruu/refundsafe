"""Creates the payments for a run. The same seed always gives the same payments."""

import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

INDIA = timezone(timedelta(hours=5, minutes=30))
# 15 minutes before midnight, which is 15 real seconds. Refunds paid by the bank on one day are
# then confirmed on the next, so using the wrong date is noticed.
START = datetime(2027, 1, 10, 23, 45, tzinfo=INDIA)


@dataclass(frozen=True)
class Planned:
    ref: str
    kind: str
    amount: int  # paise
    paid_at: datetime
    first_status: str  # what the bank says at the start
    last_status: str  # what the bank says in the end


def make_plan(seed: int, count: int) -> list[Planned]:
    rng = random.Random(seed)  # noqa: S311
    statuses = {
        ("FAILED", "FAILED"): 80,
        ("SUCCEEDED", "SUCCEEDED"): 8,
        ("PENDING", "FAILED"): 8,
        ("PENDING", "PENDING"): 2,
        ("PENDING", "SUCCEEDED"): 2,
    }
    plan = []
    for n in range(count):
        first, last = rng.choices(list(statuses), list(statuses.values()))[0]
        amount = rng.choices(
            [rng.randint(1, 999_999), 1_000_000, 1_000_001, rng.randint(1_000_002, 10_000_000)],
            [88, 2, 2, 8],
        )[0]
        plan.append(
            Planned(
                ref=f"UPI-{seed}-{n}",
                kind=rng.choice(["TRANSFER", "MERCHANT"]),
                amount=amount,
                paid_at=START - timedelta(seconds=rng.randint(0, 9 * 24 * 3600)),
                first_status=first,
                last_status=last,
            )
        )
    return plan
