"""Talks to the bank. Every reply becomes a clear yes, a clear no, or "we do not know"."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from urllib.parse import quote

import httpx

from refundsafe.rules.engine import BankStatus


class Outcome(StrEnum):
    COMPLETED = "COMPLETED"
    REFUSED = "REFUSED"
    IN_PROGRESS = "IN_PROGRESS"
    NOT_FOUND = "NOT_FOUND"  # the bank does not know this key, or not yet
    UNCLEAR = "UNCLEAR"  # no reply, or one we cannot trust
    CONFLICT = "CONFLICT"  # the bank disagrees about what was asked: a person must look


@dataclass(frozen=True)
class Reply:
    outcome: Outcome
    bank_reference: str | None = None
    completed_at: datetime | None = None
    reason: str | None = None


PATHS = {"REVERSAL": "/reversals", "COMPENSATION": "/credits"}
BANK_KINDS = {"REVERSAL": "REVERSAL", "COMPENSATION": "CREDIT"}


class BankClient:
    def __init__(self, http: httpx.Client):
        self._http = http  # must have a timeout well below the worker's lease

    def send(self, kind: str, key: str, transaction_id: str, amount: int) -> Reply:
        body = {"key": key, "transaction_id": transaction_id, "amount_paise": amount}
        status, data = self._ask("POST", PATHS[kind], json=body)
        expected = {**body, "kind": BANK_KINDS[kind]}
        if status in (200, 202):
            return _read(data, expected)
        if status == 409:
            detail = _dict(_dict(data).get("detail"))
            if detail.get("code") == "ALREADY_REVERSED" and kind == "REVERSAL":
                # Someone else, perhaps the bank itself, already returned this payment.
                del expected["key"]
                return _read(detail.get("existing"), expected)
            return Reply(Outcome.CONFLICT, reason=str(detail.get("code") or "Conflict"))
        if status is not None and 400 <= status < 500 and status not in (408, 429):
            return Reply(Outcome.CONFLICT, reason=f"The bank rejected the request ({status})")
        return Reply(Outcome.UNCLEAR, reason="No clear reply")

    def check(self, kind: str, key: str, transaction_id: str, amount: int) -> Reply:
        status, data = self._ask("GET", f"/movements/{key}")
        if status == 200:
            expected = {
                "key": key,
                "transaction_id": transaction_id,
                "amount_paise": amount,
                "kind": BANK_KINDS[kind],
            }
            return _read(data, expected)
        if status == 202:
            return Reply(Outcome.IN_PROGRESS)
        if status == 404:
            return Reply(Outcome.NOT_FOUND)
        return Reply(Outcome.UNCLEAR, reason="No clear reply")

    def payment(
        self, transaction_id: str, kind: str, amount: int
    ) -> tuple[BankStatus | None, str | None]:
        """Ask what became of a payment: (status, None), (None, disagreement) or (None, None)."""
        status, data = self._ask("GET", f"/payments/{quote(transaction_id, safe='')}")
        if status == 404:
            return None, "it does not know this payment"
        data = _dict(data)
        if status != 200 or data.get("status") not in list(BankStatus):
            return None, None
        expected = {"transaction_id": transaction_id, "kind": kind, "amount_paise": amount}
        for name, value in expected.items():
            if data.get(name) != value:
                return None, f"it has another {name.replace('_', ' ')}"
        return BankStatus(data["status"]), None

    def _ask(self, method: str, path: str, **options) -> tuple[int | None, object]:
        try:
            response = self._http.request(method, path, **options)
        except httpx.HTTPError:
            return None, None
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _read(data: object, expected: dict) -> Reply:
    data = _dict(data)
    if not data:
        return Reply(Outcome.UNCLEAR, reason="The reply could not be read")
    if any(data.get(name) != value for name, value in expected.items()):
        return Reply(Outcome.CONFLICT, reason="The bank's answer is about something else")
    match data.get("status"):
        case "COMPLETED":
            reference = data.get("bank_reference")
            try:
                completed_at = datetime.fromisoformat(data["completed_at"])
            except (KeyError, TypeError, ValueError):
                completed_at = None
            if reference and completed_at and completed_at.tzinfo:
                return Reply(Outcome.COMPLETED, str(reference), completed_at)
        case "REFUSED":
            return Reply(Outcome.REFUSED, reason=str(data.get("reason") or "No reason given"))
        case "IN_PROGRESS":
            return Reply(Outcome.IN_PROGRESS)
    return Reply(Outcome.UNCLEAR, reason="The reply could not be read")
