"""A worker or detector in its own process, which can be killed at any moment.

It runs the real code. Only the clock is faster, and it may kill itself at a crash point.
"""

import json
import os
import random
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy.exc import SQLAlchemyError

from break_it.orphan import stop_with_parent
from refundsafe.db import make_engine
from refundsafe.detector.detector import Detector
from refundsafe.money.bank_client import BankClient
from refundsafe.worker.worker import Worker


@dataclass(frozen=True)
class FastClock:
    """A clock that all processes share: `speed` seconds pass in each real second."""

    start: str
    real_start: float
    speed: float

    def now(self) -> datetime:
        passed = (time.time() - self.real_start) * self.speed
        return datetime.fromisoformat(self.start) + timedelta(seconds=passed)


def main(role: str, name: str, clock: dict, bank_url: str, database_url: str, **death) -> None:
    clock = FastClock(**clock)
    rng = random.Random(name)  # noqa: S311

    def at(point: str) -> None:
        if point == death.get("die_at") or rng.random() < death.get("die_chance", 0):
            os.kill(os.getpid(), signal.SIGKILL)

    engine = make_engine(database_url)
    with httpx.Client(base_url=bank_url, timeout=0.3) as http:
        bank = BankClient(http)
        if role == "worker":
            job = Worker(engine, bank, name=name, clock=clock.now, at=at)
        else:
            job = Detector(
                engine, bank, clock=clock.now, sleep=lambda s: time.sleep(s / clock.speed)
            )
        while True:
            try:
                if not job.run_once():
                    time.sleep(0.05)
            except SQLAlchemyError:
                time.sleep(0.1)


if __name__ == "__main__":
    stop_with_parent()
    main(**json.loads(sys.argv[1]))
