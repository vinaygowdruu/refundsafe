"""Checks what the model wrote. Nothing else in RefundSafe sees the model's own words.

An ID or an amount counts only if the customer really wrote it. So the model can point at
something in the message, but it cannot add anything.
"""

import json
import re
from dataclasses import dataclass
from datetime import date

from refundsafe.money.amount import rupees_to_paise

NUMBER = re.compile(r"[0-9][0-9,]*(?:\.[0-9]{1,2})?(?![0-9])")


class BadOutput(ValueError):
    """The model's answer cannot be used."""


@dataclass(frozen=True)
class Found:
    transaction_id: str | None
    amount: int | None  # paise
    date: date | None


def parse(raw: str, message: str) -> Found:
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise BadOutput("Not JSON") from error
    if not isinstance(data, dict):
        raise BadOutput("Not an object")
    # Only these three fields are ever read. Anything else is thrown away here.
    return Found(
        _transaction_id(data.get("transaction_id"), message),
        _amount(data.get("amount"), message),
        _date(data.get("date")),
    )


def _transaction_id(value: object, message: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{4,40}", value):
        raise BadOutput("The ID has the wrong form")
    if not re.search(r"[0-9]", value):
        raise BadOutput("A word is not an ID")
    whole = rf"(?<![A-Za-z0-9-]){re.escape(value)}(?![A-Za-z0-9-])"
    written = re.search(whole, message, re.IGNORECASE)
    if not written:
        raise BadOutput("The ID is not in the message")
    return written[0]


def _amount(value: object, message: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise BadOutput("The amount has the wrong type")
    plain = re.sub(r"(?i)^\s*(?:rs\.?|inr|₹)\s*", "", str(value))
    try:
        amount = rupees_to_paise(plain)
    except ValueError as error:
        raise BadOutput("The amount has the wrong form") from error
    if amount not in set(_numbers(message)):
        raise BadOutput("The amount is not in the message")
    return amount


def _numbers(message: str):
    for number in NUMBER.findall(message):
        try:
            yield rupees_to_paise(number)
        except ValueError:
            continue


def _date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise BadOutput("The date has the wrong form")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise BadOutput("There is no such date") from error
