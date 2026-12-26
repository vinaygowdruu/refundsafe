"""M0: the project, Python and both databases are ready."""

import sys

import psycopg
import pytest

from refundsafe.config import PROJECT, MissingSetting, Settings, load_settings


@pytest.fixture(scope="module")
def settings() -> Settings:
    return load_settings()


def test_python_is_supported():
    assert sys.version_info >= (3, 12)


@pytest.mark.parametrize("name", ["test_database_url", "bank_test_database_url"])
def test_database_is_ready(settings, name):
    with psycopg.connect(getattr(settings, name)) as db:
        assert db.info.server_version >= 160000
        assert db.execute("SHOW server_encoding").fetchone()[0] == "UTF8"


def test_refundsafe_cannot_open_the_banks_database(settings):
    """The bank's records are proof only if RefundSafe cannot reach them."""
    ours = psycopg.conninfo.conninfo_to_dict(settings.test_database_url)
    bank = psycopg.conninfo.conninfo_to_dict(settings.bank_test_database_url)
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        psycopg.connect(**{**ours, "dbname": bank["dbname"]})


def test_missing_setting_gives_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(MissingSetting, match="DATABASE_URL is not set"):
        load_settings(tmp_path / "no-such-file")


def test_settings_do_not_show_passwords(settings):
    password = psycopg.conninfo.conninfo_to_dict(settings.database_url)["password"]
    assert password not in repr(settings)


def test_local_connections_ignore_proxy_settings():
    """Otherwise a proxy set on this computer would see customer messages."""
    for program in ("api", "detector", "worker"):
        code = (PROJECT / "src/refundsafe" / program / "__main__.py").read_text(encoding="utf-8")
        assert code.count("httpx.Client(") == code.count("trust_env=False") > 0
