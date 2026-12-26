"""The bank's own database."""

from pathlib import Path

from sqlalchemy import Engine, create_engine, make_url, text


def make_engine(url: str) -> Engine:
    # Sized for the web server's 40 threads.
    url = make_url(url).set(drivername="postgresql+psycopg")
    return create_engine(url, pool_size=10, max_overflow=30)


def create_tables(engine: Engine) -> None:
    """Create the tables if they are not there yet."""
    with engine.begin() as conn:
        if conn.execute(text("SELECT to_regclass('bank_payments')")).scalar() is None:
            sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
            conn.exec_driver_sql(sql)
        # Added in M5. Does nothing if the columns are already there.
        conn.execute(
            text(
                "ALTER TABLE sim_settings"
                " ADD COLUMN IF NOT EXISTS clock_speed double precision NOT NULL DEFAULT 0,"
                " ADD COLUMN IF NOT EXISTS clock_set_at timestamptz"
            )
        )


def rebuild_database(engine: Engine) -> None:
    """Delete everything and start again. Only for a test database."""
    if not (engine.url.database or "").endswith("_test"):
        raise RuntimeError("Only a database whose name ends in _test can be rebuilt")
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    create_tables(engine)
