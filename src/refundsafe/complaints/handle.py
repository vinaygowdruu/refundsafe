"""Turns a message into an answer (design, section 7).

The message can only help to find one of the customer's own payments. What happens to that
payment is decided by the bank's answer and the rules, exactly as without a message.
"""

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine, Row, text

from refundsafe.cases.people import NotAllowed, actor_name, check_reason
from refundsafe.detector.detector import Detector
from refundsafe.masking import mask_phones
from refundsafe.money.bank_client import BankClient
from refundsafe.reader.client import Reader, ReaderDown
from refundsafe.reader.parse import BadOutput, Found, parse
from refundsafe.rules.engine import indian_date

TIME_LIMIT = 20.0  # seconds, for both tries together
PER_HOUR = 10


class TooMany(RuntimeError):
    """This customer has sent too many messages."""


class AlreadyAnswered(RuntimeError):
    """Someone else has answered this message."""


class NotTheirs(LookupError):
    """There is no such message or payment for this customer."""


class Desk:
    """Where messages arrive."""

    def __init__(
        self,
        engine: Engine,
        bank: BankClient,
        reader: Reader,
        *,
        clock: Callable[[], datetime],
        stopwatch: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._engine, self._bank, self._reader = engine, bank, reader
        self._clock, self._stopwatch, self._sleep = clock, stopwatch, sleep

    def receive(self, customer_id: int, message: str) -> int:
        """Handle a message and return its number."""
        message = mask_phones(message)  # before it is saved, and before the model sees it
        with self._engine.begin() as conn:
            self._check_limit(conn, customer_id)
            complaint_id = self._save(conn, customer_id, message)
        try:
            found = self._read(message)
        except (ReaderDown, BadOutput):
            return complaint_id  # it waits for a person, as it was saved
        with self._engine.begin() as conn:
            matches = _search(conn, customer_id, found)
            conn.execute(
                text("UPDATE complaints SET extracted = :e WHERE id = :id"),
                {"e": json.dumps(found.__dict__, default=str), "id": complaint_id},
            )
        if len(matches) == 1:
            self._look_at(complaint_id, matches[0], actor=f"customer:{customer_id}")
        else:
            self._finish(complaint_id, "NOT_FOUND" if found.transaction_id else "CHOOSE")
        return complaint_id

    def choose(self, customer_id: int, payment_id: int) -> int:
        """The customer picked one of their own payments. No model is involved."""
        with self._engine.begin() as conn:
            _check_owner(conn, customer_id, payment_id)
            complaint_id = self._save(conn, customer_id, "(Chosen from the list)")
        self._look_at(complaint_id, payment_id, actor=f"customer:{customer_id}")
        return complaint_id

    def answer(self, complaint_id: int, user: Row, payment_id: int | None, reason: str) -> None:
        """Operations reads a message and says which payment it is about, or that none is."""
        reason = check_reason(reason)
        with self._engine.begin() as conn:
            complaint = _waiting(conn, complaint_id)
            if user.customer_id == complaint.customer_id:
                raise NotAllowed("Nobody may answer their own message")
            if payment_id is not None:
                _check_owner(conn, complaint.customer_id, payment_id)
        if payment_id is not None:
            self._look_at(complaint_id, payment_id, actor=actor_name(user.id), save=False)
        with self._engine.begin() as conn:
            _waiting(conn, complaint_id)
            conn.execute(
                text(
                    "UPDATE complaints SET result = :result, payment_id = :payment_id,"
                    " note = :note, answered_by = :user_id, answered_at = :now WHERE id = :id"
                ),
                {
                    "result": "ANSWERED" if payment_id is None else "FOUND",
                    "payment_id": payment_id,
                    "note": reason,
                    "user_id": user.id,
                    "now": self._clock(),
                    "id": complaint_id,
                },
            )

    def _check_limit(self, conn: Connection, customer_id: int) -> None:
        sent = conn.execute(
            text(
                "SELECT count(*) FROM complaints WHERE customer_id = :id AND received_at > :since"
            ),
            {"id": customer_id, "since": self._clock() - timedelta(hours=1)},
        ).scalar_one()
        if sent >= PER_HOUR:
            raise TooMany("You have sent many messages. Choose the payment from your list instead")

    def _save(self, conn: Connection, customer_id: int, message: str) -> int:
        """Saved as waiting for a person, so a crash from here on cannot lose it."""
        return conn.execute(
            text(
                "INSERT INTO complaints (customer_id, message, result, received_at)"
                " VALUES (:customer_id, :message, 'NEEDS_PERSON', :now) RETURNING id"
            ),
            {"customer_id": customer_id, "message": message, "now": self._clock()},
        ).scalar_one()

    def _read(self, message: str) -> Found:
        """Two tries at most, in 20 seconds at most."""
        began, today = self._stopwatch(), indian_date(self._clock())
        try:
            return parse(self._reader.read(message, today, timeout=TIME_LIMIT), message)
        except BadOutput:
            left = TIME_LIMIT - (self._stopwatch() - began)
            if left < 1:
                raise
            answer = self._reader.read(message, today, timeout=left, again=True)
            return parse(answer, message)

    def _look_at(
        self, complaint_id: int, payment_id: int, *, actor: str, save: bool = True
    ) -> None:
        """Do now what the detector would do on its next round."""
        detector = Detector(
            self._engine, self._bank, clock=self._clock, sleep=self._sleep, actor=actor
        )
        detector.look_at_one(payment_id)
        if save:
            self._finish(complaint_id, "FOUND", payment_id)

    def _finish(self, complaint_id: int, result: str, payment_id: int | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text("UPDATE complaints SET result = :r, payment_id = :p WHERE id = :id"),
                {"r": result, "p": payment_id, "id": complaint_id},
            )


def _search(conn: Connection, customer_id: int, found: Found) -> list[int]:
    """Payments that fit, among this customer's own and no others.

    A date cannot be checked against words like "yesterday", and models invent dates. So a date
    only helps to choose between payments of the right amount. It never finds one by itself.
    """
    if found.transaction_id:
        where, value = "upper(transaction_id) = upper(:value)", found.transaction_id
    elif found.amount:
        where, value = "amount_paise = :value", found.amount
    else:
        return []
    rows = conn.execute(
        text(f"SELECT id, paid_at FROM payments WHERE customer_id = :customer_id AND {where}"),  # noqa: S608
        {"customer_id": customer_id, "value": value},
    ).all()
    if len(rows) > 1:
        rows = [row for row in rows if indian_date(row.paid_at) == found.date] or rows
    return [row.id for row in rows]


def _check_owner(conn: Connection, customer_id: int, payment_id: int) -> None:
    owner = conn.execute(
        text("SELECT customer_id FROM payments WHERE id = :id"), {"id": payment_id}
    ).scalar()
    if owner != customer_id:
        raise NotTheirs


def _waiting(conn: Connection, complaint_id: int) -> Row:
    complaint = conn.execute(
        text("SELECT * FROM complaints WHERE id = :id FOR UPDATE"), {"id": complaint_id}
    ).one_or_none()
    if complaint is None:
        raise NotTheirs
    if complaint.result != "NEEDS_PERSON":
        raise AlreadyAnswered("This message has already been answered")
    return complaint
