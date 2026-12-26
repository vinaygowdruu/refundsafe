"""The rules, as pure functions: no database, no clock, no model."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from refundsafe.money.amount import check_paise

INDIA = ZoneInfo("Asia/Kolkata")


class PaymentKind(StrEnum):
    TRANSFER = "TRANSFER"
    MERCHANT = "MERCHANT"


class BankStatus(StrEnum):
    FAILED = "FAILED"
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"


class Action(StrEnum):
    REVERSE = "REVERSE"
    ASK_APPROVAL = "ASK_APPROVAL"
    ASK_PERSON = "ASK_PERSON"
    REJECT = "REJECT"
    WAIT = "WAIT"


@dataclass(frozen=True)
class RuleSet:
    version: int
    deadline_days: Mapping[PaymentKind, int]
    compensation_per_day: int  # paise
    approval_above: int  # paise


@dataclass(frozen=True)
class Decision:
    action: Action
    rule_id: str
    rule_version: int
    reason: str


def indian_date(moment: datetime) -> date:
    if moment.tzinfo is None:
        raise ValueError("Time must include a time zone")
    return moment.astimezone(INDIA).date()


def deadline(kind: PaymentKind, paid_at: datetime, rules: RuleSet) -> date:
    return indian_date(paid_at) + timedelta(days=rules.deadline_days[kind])


def days_late(reversed_at: datetime, due: date) -> int:
    """Uses the bank's completion time, not the time we heard about it."""
    return max(0, (indian_date(reversed_at) - due).days)


def compensation(reversed_at: datetime, due: date, rules: RuleSet) -> int:
    return days_late(reversed_at, due) * rules.compensation_per_day


def decide(status: BankStatus, amount: int, today: date, due: date, rules: RuleSet) -> Decision:
    check_paise(amount)

    def result(action: Action, rule_id: str, reason: str) -> Decision:
        return Decision(action, rule_id, rules.version, reason)

    if status is BankStatus.SUCCEEDED:
        return result(Action.REJECT, "STATUS", "The payment succeeded, so nothing is owed")
    if status is BankStatus.PENDING:
        if today < due:
            return result(Action.WAIT, "DEADLINE", "Still pending before the deadline")
        return result(Action.ASK_PERSON, "DEADLINE", "Still pending on the deadline date")
    if amount > rules.approval_above:
        return result(Action.ASK_APPROVAL, "APPROVAL", "Above the automatic limit")
    return result(Action.REVERSE, "APPROVAL", "Within the automatic limit")
