"""Loads the rules in force from the database."""

from datetime import datetime

from sqlalchemy import Connection, text

from refundsafe.rules.engine import PaymentKind, RuleSet


class RulesUnavailable(RuntimeError):
    """The rules in force are missing or incomplete. A person must take over."""


def load_rules(conn: Connection, now: datetime) -> RuleSet:
    """Return the newest version in force. Never falls back to an older one."""
    version = conn.execute(
        text("SELECT max(version) FROM rules WHERE effective_from <= :now"), {"now": now}
    ).scalar()
    if version is None:
        raise RulesUnavailable("No rules are in force")
    return load_version(conn, version)


def load_version(conn: Connection, version: int) -> RuleSet:
    """Return one version, for a case that started with it."""
    rows = conn.execute(
        text("SELECT rule_id, rule_values FROM rules WHERE version = :version"),
        {"version": version},
    )
    found = {row.rule_id: row.rule_values for row in rows}
    try:
        return RuleSet(
            version=version,
            deadline_days={kind: _number(found["DEADLINE"][kind]) for kind in PaymentKind},
            compensation_per_day=_number(found["COMPENSATION"]["paise_per_day"]),
            approval_above=_number(found["APPROVAL"]["above_paise"]),
        )
    except (KeyError, TypeError) as error:
        raise RulesUnavailable(f"Rules version {version} is incomplete: {error}") from error


def _number(value: object) -> int:
    if type(value) is not int or value < 0:
        raise TypeError(f"{value!r} is not a whole number")
    return value
