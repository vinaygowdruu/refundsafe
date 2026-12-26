"""Settings, read from the environment or the project's .env file."""

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]


class MissingSetting(RuntimeError):
    """A required setting is not present."""


@dataclass(frozen=True)
class Settings:
    # repr=False keeps passwords out of logs and error messages.
    # The owner creates tables. The application has fewer rights.
    database_url: str = field(repr=False)
    app_database_url: str = field(repr=False)
    test_app_database_url: str = field(repr=False)
    test_database_url: str = field(repr=False)
    bank_url: str
    reader_url: str
    bank_database_url: str = field(repr=False)
    bank_test_database_url: str = field(repr=False)


def read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    return values


def load_settings(env_file: Path = PROJECT / ".env") -> Settings:
    values = {**read_env_file(env_file), **os.environ}

    def need(name: str) -> str:
        if not values.get(name):
            raise MissingSetting(f"{name} is not set. Run scripts/setup.sh first.")
        return values[name]

    return Settings(
        database_url=need("DATABASE_URL"),
        app_database_url=need("APP_DATABASE_URL"),
        test_app_database_url=need("TEST_APP_DATABASE_URL"),
        test_database_url=need("TEST_DATABASE_URL"),
        bank_url=values.get("BANK_URL") or "http://127.0.0.1:8161",
        reader_url=values.get("READER_URL") or "http://127.0.0.1:8162",
        bank_database_url=need("BANK_DATABASE_URL"),
        bank_test_database_url=need("BANK_TEST_DATABASE_URL"),
    )
