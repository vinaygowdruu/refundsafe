"""Look for failed payments every minute: python -m refundsafe.detector"""

import logging
import time
from datetime import UTC, datetime

import httpx
from sqlalchemy.exc import SQLAlchemyError

from refundsafe.config import load_settings
from refundsafe.db import make_engine
from refundsafe.detector.detector import Detector
from refundsafe.money.bank_client import BankClient

log = logging.getLogger("refundsafe.detector")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = load_settings()
    with httpx.Client(base_url=settings.bank_url, timeout=5) as http:
        engine = make_engine(settings.app_database_url)
        clock = lambda: datetime.now(UTC)  # noqa: E731
        detector = Detector(engine, BankClient(http), clock=clock, sleep=time.sleep)
        log.info("Detector started")
        while True:
            try:
                found = detector.run_once()
                if found:
                    log.info("Opened %s cases", found)
            except SQLAlchemyError as error:
                log.warning("Database problem, trying again later: %s", type(error).__name__)
            time.sleep(60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Stopped")
