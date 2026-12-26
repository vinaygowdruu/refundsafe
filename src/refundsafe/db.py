"""Database connections and schema changes."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, make_url, text

from refundsafe.config import PROJECT


def make_engine(url: str) -> Engine:
    return create_engine(make_url(url).set(drivername="postgresql+psycopg"))


def upgrade(engine: Engine) -> None:
    """Bring the tables up to date. Needs the owner's connection."""
    config = Config()
    config.set_main_option("script_location", str(PROJECT / "migrations").replace("%", "%%"))
    config.attributes["engine"] = engine
    command.upgrade(config, "head")


def rebuild_database(engine: Engine) -> None:
    """Delete everything and start again. Only for a test database."""
    if not (engine.url.database or "").endswith("_test"):
        raise RuntimeError("Only a database whose name ends in _test can be rebuilt")
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    upgrade(engine)


if __name__ == "__main__":
    from refundsafe.config import load_settings

    upgrade(make_engine(load_settings().database_url))
    print("Database is up to date")
