"""Task 3.1: a clear yes, a clear no, and everything in between."""

import json

import httpx
import pytest

from refundsafe.money.bank_client import BankClient, Outcome

ASKED = {"key": "rs:1:reversal", "transaction_id": "UPI1", "amount_paise": 200_000}
DONE = {
    **ASKED,
    "kind": "REVERSAL",
    "status": "COMPLETED",
    "bank_reference": "B1",
    "completed_at": "2027-01-04T06:30:00+00:00",
}


def answer(status, body):
    """Send one reversal and one status check to a bank that always gives this reply."""

    def reply(request):
        if isinstance(body, Exception):
            raise body
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(status, content=content)

    http = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://bank")
    bank = BankClient(http)
    asked = ("REVERSAL", ASKED["key"], ASKED["transaction_id"], ASKED["amount_paise"])
    return bank.send(*asked), bank.check(*asked)


def test_clear_yes():
    for reply in answer(200, DONE):
        assert (reply.outcome, reply.bank_reference) == (Outcome.COMPLETED, "B1")
        assert reply.completed_at.isoformat() == DONE["completed_at"]


def test_clear_no():
    body = {**ASKED, "kind": "REVERSAL", "status": "REFUSED", "reason": "ACCOUNT_CLOSED"}
    for reply in answer(200, body):
        assert (reply.outcome, reply.reason) == (Outcome.REFUSED, "ACCOUNT_CLOSED")


def test_in_progress():
    body = {**ASKED, "kind": "REVERSAL", "status": "IN_PROGRESS"}
    assert {r.outcome for r in answer(202, body)} == {Outcome.IN_PROGRESS}


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (504, {}),
        (500, b"<html>oops"),
        (429, {}),
        (200, b"half a rep"),
        (200, []),
        (200, {**DONE, "status": "SOMETHING_NEW"}),
        (200, {**DONE, "bank_reference": None}),
        (200, {**DONE, "completed_at": "yesterday"}),
        (200, {**DONE, "completed_at": "2027-01-04T06:30:00"}),  # no time zone
        (0, httpx.ReadTimeout("slow")),
        (0, httpx.ConnectError("down")),
        (0, httpx.RemoteProtocolError("cut off")),
    ],
)
def test_anything_strange_is_unclear(status, body):
    assert {r.outcome for r in answer(status, body)} == {Outcome.UNCLEAR}


@pytest.mark.parametrize(
    "change", [{"key": "other"}, {"amount_paise": 1}, {"transaction_id": "X"}, {"kind": "CREDIT"}]
)
def test_an_answer_about_something_else_is_never_accepted(change):
    assert {r.outcome for r in answer(200, {**DONE, **change})} == {Outcome.CONFLICT}


@pytest.mark.parametrize(
    ("status", "change", "expected"),
    [
        (200, {}, ("FAILED", None)),
        (200, {"status": "PENDING"}, ("PENDING", None)),
        (200, {"status": "NEW"}, (None, None)),
        (504, {}, (None, None)),
        (404, {}, (None, "it does not know this payment")),
        (200, {"amount_paise": 1}, (None, "it has another amount paise")),
        (200, {"kind": "MERCHANT"}, (None, "it has another kind")),
        (200, {"transaction_id": "X"}, (None, "it has another transaction id")),
    ],
)
def test_payment_status(status, change, expected):
    body = {"transaction_id": "UPI1", "kind": "TRANSFER", "amount_paise": 5, "status": "FAILED"}
    transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body | change))
    bank = BankClient(httpx.Client(transport=transport, base_url="http://bank"))
    assert bank.payment("UPI1", "TRANSFER", 5) == expected


def test_not_found_means_different_things():
    sent, checked = answer(404, {"detail": "Unknown"})
    assert sent.outcome is Outcome.CONFLICT  # the bank does not know the payment
    assert checked.outcome is Outcome.NOT_FOUND  # the bank does not know the key


def test_already_reversed_returns_the_existing_reversal():
    existing = {**DONE, "key": "someone-else"}
    sent, _ = answer(409, {"detail": {"code": "ALREADY_REVERSED", "existing": existing}})
    assert (sent.outcome, sent.bank_reference) == (Outcome.COMPLETED, "B1")


def test_already_reversed_for_another_amount_is_a_conflict():
    existing = {**DONE, "key": "someone-else", "amount_paise": 5}
    sent, _ = answer(409, {"detail": {"code": "ALREADY_REVERSED", "existing": existing}})
    assert sent.outcome is Outcome.CONFLICT


@pytest.mark.parametrize("body", [{"detail": {"code": "KEY_REUSED", "existing": DONE}}, {}, b"?"])
def test_other_conflicts(body):
    assert answer(409, body)[0].outcome is Outcome.CONFLICT
