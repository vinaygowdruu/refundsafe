"""Shared test tools. Every test runs against a real PostgreSQL database."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from bank_sim.app import create_app
from bank_sim.database import make_engine as make_bank_engine
from bank_sim.database import rebuild_database as rebuild_bank
from refundsafe.config import load_settings
from refundsafe.db import make_engine, rebuild_database

IST = ZoneInfo("Asia/Kolkata")


def ist(year, month, day, hour=12, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=IST)


NOW = ist(2027, 1, 4)


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def owner_engine(settings):
    engine = make_engine(settings.test_database_url)
    rebuild_database(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(settings, owner_engine):
    engine = make_engine(settings.test_app_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def owner(owner_engine):
    """The database owner. Everything is undone after the test."""
    with owner_engine.connect() as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def committed(owner_engine):
    """For tests that must really commit. The database is rebuilt afterwards."""
    yield
    rebuild_database(owner_engine)


def add_customer(conn, name="Asha"):
    return conn.execute(
        text("INSERT INTO customers (name, phone_masked) VALUES (:n, 'XXXXXX1234') RETURNING id"),
        {"n": name},
    ).scalar_one()


def add_payment(
    conn, *, ref="UPI1", kind="TRANSFER", amount=200_000, paid_at=None, status="FAILED"
):
    return conn.execute(
        text(
            "INSERT INTO payments (transaction_id, customer_id, kind, amount_paise, paid_at,"
            " bank_status) VALUES (:r, :c, :k, :a, :p, :s) RETURNING id"
        ),
        {
            "r": ref,
            "c": add_customer(conn),
            "k": kind,
            "a": amount,
            "p": paid_at or ist(2027, 1, 1),
            "s": status,
        },
    ).scalar_one()


@pytest.fixture
def db(owner):
    """A connection with only the application's rights, plus one failed payment."""
    owner.info["payment_id"] = add_payment(owner)
    owner.execute(text("SET LOCAL ROLE refundsafe_app"))
    return owner


@pytest.fixture
def payment_id(db):
    return db.info["payment_id"]


@pytest.fixture(scope="session")
def bank_engine(settings):
    engine = make_bank_engine(settings.bank_test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def world(app_engine, owner_engine, bank_engine):
    from world import World  # imported here because world.py uses this file

    rebuild_database(owner_engine)
    rebuild_bank(bank_engine)
    with TestClient(create_app(bank_engine)) as http:
        world = World(app_engine, owner_engine, bank_engine, http)
        world.set_time(world.now)
        yield world
    rebuild_database(owner_engine)
