"""The simulated bank in its own process, on the bank's test database."""

import sys

import uvicorn

from bank_sim.app import create_app
from bank_sim.database import make_engine
from break_it.orphan import stop_with_parent
from refundsafe.config import load_settings

if __name__ == "__main__":
    stop_with_parent()
    app = create_app(make_engine(load_settings().bank_test_database_url))
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="critical")
