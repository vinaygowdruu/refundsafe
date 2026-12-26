"""The double-entry ledger (design, section 5). Entries are only ever added."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import Connection, text

from refundsafe.money.amount import check_paise


class Account(StrEnum):
    BANK_SETTLEMENT = "BANK_SETTLEMENT"
    REFUND_OWED = "REFUND_OWED"
    COMPENSATION_EXPENSE = "COMPENSATION_EXPENSE"
    COMPENSATION_OWED = "COMPENSATION_OWED"


class Event(StrEnum):
    REFUND_DUE = "REFUND_DUE"
    REVERSAL_CONFIRMED = "REVERSAL_CONFIRMED"
    COMPENSATION_DUE = "COMPENSATION_DUE"
    COMPENSATION_CONFIRMED = "COMPENSATION_CONFIRMED"
    REFUND_CANCELLED = "REFUND_CANCELLED"
    REFUND_PAID_ANOTHER_WAY = "REFUND_PAID_ANOTHER_WAY"
    COMPENSATION_PAID_ANOTHER_WAY = "COMPENSATION_PAID_ANOTHER_WAY"


# event: (debit, credit)
ENTRIES = {
    Event.REFUND_DUE: (Account.BANK_SETTLEMENT, Account.REFUND_OWED),
    Event.REVERSAL_CONFIRMED: (Account.REFUND_OWED, Account.BANK_SETTLEMENT),
    Event.COMPENSATION_DUE: (Account.COMPENSATION_EXPENSE, Account.COMPENSATION_OWED),
    Event.COMPENSATION_CONFIRMED: (Account.COMPENSATION_OWED, Account.BANK_SETTLEMENT),
    Event.REFUND_CANCELLED: (Account.REFUND_OWED, Account.BANK_SETTLEMENT),
    Event.REFUND_PAID_ANOTHER_WAY: (Account.REFUND_OWED, Account.BANK_SETTLEMENT),
    Event.COMPENSATION_PAID_ANOTHER_WAY: (Account.COMPENSATION_OWED, Account.BANK_SETTLEMENT),
}


def post(conn: Connection, case_id: int, event: Event, amount: int, *, now: datetime) -> None:
    """Record one event once. The caller commits, together with the matching case change."""
    check_paise(amount)
    debit, credit = ENTRIES[event]
    transaction_id = conn.execute(
        text(
            "INSERT INTO ledger_transactions (case_id, event, recorded_at)"
            " VALUES (:case_id, :event, :now) RETURNING id"
        ),
        {"case_id": case_id, "event": event, "now": now},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO ledger_entries (transaction_id, account, debit_paise, credit_paise)"
            " VALUES (:t, :debit, :a, 0), (:t, :credit, 0, :a)"
        ),
        {"t": transaction_id, "debit": debit, "credit": credit, "a": amount},
    )


def balances(conn: Connection, case_id: int) -> dict[Account, int]:
    """Debits minus credits for each account. A minus sign on an 'owed' account means we owe it."""
    rows = conn.execute(
        text(
            "SELECT e.account, sum(e.debit_paise - e.credit_paise)::bigint AS balance"
            " FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id"
            " WHERE t.case_id = :id GROUP BY e.account"
        ),
        {"id": case_id},
    )
    found = {row.account: row.balance for row in rows}
    return {account: found.get(account, 0) for account in Account}
