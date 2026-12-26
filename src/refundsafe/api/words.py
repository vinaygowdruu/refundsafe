"""How states, money and dates are written on the screen."""

from datetime import date, datetime

from refundsafe.rules.engine import INDIA

STAFF = {
    "OPEN": "Opened",
    "AWAITING_APPROVAL": "Waiting for approval",
    "READY": "Ready to return",
    "REVERSING": "Asking the bank",
    "REVERSED": "Money returned",
    "COMPENSATING": "Paying compensation",
    "MANUAL_REVIEW": "Needs a person",
    "CLOSED": "Finished",
    "REJECTED": "Nothing owed",
    "PAID_ANOTHER_WAY": "Paid another way",
}
TONE = {
    "AWAITING_APPROVAL": "wait",
    "MANUAL_REVIEW": "wait",
    "CLOSED": "done",
    "PAID_ANOTHER_WAY": "done",
    "REJECTED": "none",
}
_RETURNING = "We are returning your money"
_CHECKING = "We are checking your payment"
CUSTOMER = {
    "OPEN": _CHECKING,
    "AWAITING_APPROVAL": _CHECKING,
    "MANUAL_REVIEW": _CHECKING,
    "READY": _RETURNING,
    "REVERSING": _RETURNING,
    "REVERSED": "Your money is back",
    "COMPENSATING": "Your money is back, and compensation for the delay is on its way",
    "CLOSED": "Your money is back",
    "REJECTED": "This payment went through, so nothing is owed",
    "PAID_ANOTHER_WAY": "We paid you another way",
}
NO_CASE = {  # a payment that was looked at, but needs no case now
    "SUCCEEDED": "This payment went through, so nothing is owed",
    "PENDING": "This payment is still being processed. If it fails, we return it by ourselves",
    "FAILED": _CHECKING,
}
ANSWERS = {
    "NEEDS_PERSON": "Thank you. A person will read your message",
    "NOT_FOUND": "We couldn't find this payment in your account",
    "CHOOSE": "Which payment do you mean?",
    "ANSWERED": "We read your message and could not find a failed payment",
}
KINDS = {"TRANSFER": "Transfer to a person", "MERCHANT": "Payment to a shop"}
MOVEMENTS = {"REVERSAL": "Refund", "COMPENSATION": "Compensation"}
MOVEMENT_STATES = {
    "SENT": "Sent, not confirmed yet",
    "CONFIRMED": "Confirmed by the bank",
    "REFUSED": "Refused by the bank",
}


def rupees(paise: int) -> str:
    """Indian grouping: 1,50,000.00"""
    whole, rest = divmod(abs(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    while head:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"{'-' if paise < 0 else ''}₹{tail}.{rest:02}"


def day(value: date | datetime | None) -> str:
    if value is None:
        return "Not set"
    if isinstance(value, datetime):
        value = value.astimezone(INDIA)
    return f"{value.day} {value:%B %Y}"


def moment(value: datetime | None) -> str:
    if value is None:
        return ""
    return f"{day(value)}, {value.astimezone(INDIA):%H:%M:%S}"
