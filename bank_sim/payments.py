"""How the bank moves money: once per key, and one reversal per payment."""

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, text


class Conflict(Exception):
    def __init__(self, code: str, existing: dict):
        super().__init__(code)
        self.code, self.existing = code, existing


class UnknownPayment(Exception):
    pass


def bank_time(settings) -> datetime:
    real = datetime.now(UTC)
    if settings.clock is None:
        return real
    if not settings.clock_speed:
        return settings.clock
    return settings.clock + (real - settings.clock_set_at) * settings.clock_speed


def find(conn: Connection, key: str, settings) -> dict | None:
    """Return a movement by its key, unless the bank has forgotten the key."""
    _finish_slow_payments(conn)
    if settings.forget_after_hours is not None:
        conn.execute(
            text(
                "UPDATE bank_movements SET key_forgotten = true"
                " WHERE key = :key AND received_at < :t"
            ),
            {"key": key, "t": bank_time(settings) - timedelta(hours=settings.forget_after_hours)},
        )
    return _one(conn, "key = :value AND NOT key_forgotten", key)


def move(
    conn: Connection,
    *,
    kind: str,
    key: str,
    transaction_id: str,
    amount: int,
    settings,
    refuse: bool = False,
    slow: bool = False,
) -> dict:
    """Move money, or return what this key already did."""
    # One request at a time per key and per payment, always locked in the same order.
    for number, name in ((2, key), (3, transaction_id)):
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, :number))"),
            {"name": name, "number": number},
        )
    existing = find(conn, key, settings)
    if existing:
        same = (existing["kind"], existing["transaction_id"], existing["amount_paise"])
        if same != (kind, transaction_id, amount):
            raise Conflict("KEY_REUSED", existing)
        return existing

    payment = conn.execute(
        text("SELECT status, amount_paise FROM bank_payments WHERE transaction_id = :id"),
        {"id": transaction_id},
    ).one_or_none()
    if payment is None:
        raise UnknownPayment(transaction_id)

    reason = "ACCOUNT_CLOSED" if refuse else None
    if kind == "REVERSAL":
        earlier = _one(
            conn,
            "transaction_id = :value AND kind = 'REVERSAL' AND status <> 'REFUSED'",
            transaction_id,
        )
        if earlier:
            raise Conflict("ALREADY_REVERSED", earlier)
        if payment.status != "FAILED":
            reason = "PAYMENT_NOT_FAILED"
        elif payment.amount_paise != amount:
            reason = "WRONG_AMOUNT"

    now = bank_time(settings)
    status = "REFUSED" if reason else "IN_PROGRESS" if slow else "COMPLETED"
    delay = timedelta(seconds=settings.slow_seconds if slow else 0)
    conn.execute(
        text(
            "INSERT INTO bank_movements (key, kind, transaction_id, amount_paise, status, reason,"
            " bank_reference, completed_at, received_at, ready_at) VALUES (:key, :kind, :tx,"
            " :amount, :status, :reason, :reference, :completed, :now, :ready)"
        ),
        {
            "key": key,
            "kind": kind,
            "tx": transaction_id,
            "amount": amount,
            "status": status,
            "reason": reason,
            "reference": None if reason else f"BANK-{secrets.token_hex(6).upper()}",
            "completed": None if reason else now + delay,
            "now": now,
            "ready": datetime.now(UTC) + delay / (settings.clock_speed or 1) if slow else None,
        },
    )
    return _one(conn, "key = :value AND NOT key_forgotten", key)


def _finish_slow_payments(conn: Connection) -> None:
    conn.execute(
        text(
            "UPDATE bank_movements SET status = 'COMPLETED' WHERE id IN (SELECT id"
            " FROM bank_movements WHERE status = 'IN_PROGRESS' AND ready_at <= clock_timestamp()"
            " FOR UPDATE SKIP LOCKED)"  # requests at the same moment do not wait for each other
        )
    )


def _one(conn: Connection, where: str, value: str) -> dict | None:
    row = conn.execute(
        text(f"SELECT * FROM bank_movements WHERE {where}"),  # noqa: S608 - fixed text only
        {"value": value},
    ).one_or_none()
    if row is None:
        return None
    reply = {
        "key": row.key,
        "kind": row.kind,
        "transaction_id": row.transaction_id,
        "amount_paise": row.amount_paise,
        "status": row.status,
    }
    if row.status == "COMPLETED":
        reply["bank_reference"] = row.bank_reference
        reply["completed_at"] = row.completed_at.astimezone(UTC).isoformat()
    if row.status == "REFUSED":
        reply["reason"] = row.reason
    return reply
