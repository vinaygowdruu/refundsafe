"""Start the simulated bank: python -m bank_sim"""

import uvicorn

from bank_sim.app import create_app
from bank_sim.database import make_engine
from refundsafe.config import load_settings

if __name__ == "__main__":
    app = create_app(make_engine(load_settings().bank_database_url))
    uvicorn.run(app, host="127.0.0.1", port=8161, log_level="warning")
