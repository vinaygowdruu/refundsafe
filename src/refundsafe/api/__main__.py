"""Start the web app: python -m refundsafe.api, then open http://localhost:8160"""

from datetime import UTC, datetime

import httpx
import uvicorn

from refundsafe.api.app import create_web
from refundsafe.config import load_settings
from refundsafe.db import make_engine
from refundsafe.masking import setup_logging
from refundsafe.money.bank_client import BankClient
from refundsafe.reader.client import HttpReader

if __name__ == "__main__":
    setup_logging()
    settings = load_settings()
    with (
        httpx.Client(base_url=settings.bank_url, timeout=5, trust_env=False) as http,
        httpx.Client(base_url=settings.reader_url, trust_env=False) as model,
    ):
        engine = make_engine(settings.app_database_url)
        app = create_web(
            engine,
            BankClient(http),
            clock=lambda: datetime.now(UTC),
            reader=HttpReader(model),
        )
        # Only this computer can open it. log_config=None: use the masked log above.
        uvicorn.run(app, host="127.0.0.1", port=8160, log_config=None, access_log=False)
