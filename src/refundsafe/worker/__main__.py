"""Run a worker until it is stopped: python -m refundsafe.worker"""

import logging
import os
import socket
import time
import uuid
from datetime import UTC, datetime

import httpx
from sqlalchemy.exc import SQLAlchemyError

from refundsafe.config import load_settings
from refundsafe.db import make_engine
from refundsafe.money.bank_client import BankClient
from refundsafe.worker.worker import Worker

log = logging.getLogger("refundsafe.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = load_settings()
    # A new name each time, so a restarted worker never thinks an old lease is its own.
    name = f"worker:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    with httpx.Client(base_url=settings.bank_url, timeout=5) as http:
        worker = Worker(
            make_engine(settings.app_database_url),
            BankClient(http),
            name=name,
            clock=lambda: datetime.now(UTC),
        )
        log.info("%s started", name)
        while True:
            try:
                if not worker.run_once():
                    time.sleep(1)
            except SQLAlchemyError as error:
                # Nothing is sent without a saved movement, so it is safe to try again later.
                log.warning("Database problem, trying again in 5 seconds: %s", type(error).__name__)
                time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Stopped")
