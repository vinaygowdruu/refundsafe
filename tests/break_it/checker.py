"""Compares three records: what should have happened, our database, and the bank's database.

This file must not use any RefundSafe or bank code. If it did, both could be wrong together.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import Connection, text

from break_it.plan import INDIA, Planned

DAYS = {"TRANSFER": 1, "MERCHANT": 5}
PER_DAY = 100_00  # Rs 100 in paise
OWED = ("REFUND_OWED", "COMPENSATION_OWED")


def check(
    plan: Iterable[Planned], ours: Connection, bank: Connection, *, finished: bool
) -> list[str]:
    """Return every problem found. An empty list means that all three records agree.

    With finished=False, cases may still be on their way. Nothing may be wrong even then.
    """
    problems: list[str] = []
    cases = defaultdict(list)
    for row in ours.execute(
        text(
            "SELECT c.*, p.transaction_id AS ref FROM cases c"
            " JOIN payments p ON p.id = c.payment_id"
        )
    ):
        cases[row.ref].append(row)
    movements = defaultdict(dict)
    for row in ours.execute(text("SELECT * FROM movements")):
        movements[row.case_id][row.kind] = row
    books = defaultdict(lambda: defaultdict(int))  # case: account: balance
    events = defaultdict(dict)  # case: event: amount
    for row in ours.execute(
        text(
            "SELECT t.id, t.case_id, t.event, e.account, e.debit_paise, e.credit_paise"
            " FROM ledger_transactions t LEFT JOIN ledger_entries e ON e.transaction_id = t.id"
        )
    ):
        books[row.case_id][row.account] += (row.debit_paise or 0) - (row.credit_paise or 0)
        events[row.case_id][row.event] = max(row.debit_paise or 0, row.credit_paise or 0)
        books[("transaction", row.id)]["total"] += (row.debit_paise or 0) - (row.credit_paise or 0)
    history = defaultdict(list)
    for row in ours.execute(text("SELECT * FROM audit_events ORDER BY id")):
        history[row.case_id].append(row)
    other = {
        row.case_id: row
        for row in ours.execute(text("SELECT * FROM other_payments WHERE status = 'APPROVED'"))
    }
    paid = defaultdict(lambda: defaultdict(list))
    refused = defaultdict(set)
    for row in bank.execute(text("SELECT * FROM bank_movements ORDER BY id")):
        if row.status == "REFUSED":
            refused[row.transaction_id].add(row.kind)
        else:  # slow payments will complete, so they count
            paid[row.transaction_id][row.kind].append(row)

    for (kind, number), accounts in [(k, v) for k, v in books.items() if isinstance(k, tuple)]:
        if accounts["total"] != 0:
            problems.append(f"ledger {kind} {number} does not balance")

    planned = {p.ref: p for p in plan}
    for ref in set(paid) - set(planned):
        problems.append(f"{ref}: the bank paid something nobody planned")

    for ref, p in planned.items():

        def bad(message, ref=ref):
            problems.append(f"{ref}: {message}")

        reversals, credits = paid[ref]["REVERSAL"], paid[ref]["CREDIT"]
        if len(reversals) > 1:
            bad(f"returned {len(reversals)} times")
        if len(credits) > 1:
            bad(f"compensated {len(credits)} times")
        if any(row.amount_paise != p.amount for row in reversals):
            bad("the wrong amount was returned")
        if credits and not reversals:
            bad("compensated without a return")
        due = p.paid_at.astimezone(INDIA).date() + timedelta(days=DAYS[p.kind])
        extra = 0
        if reversals:
            returned_on = reversals[0].completed_at.astimezone(INDIA).date()
            extra = max(0, (returned_on - due).days) * PER_DAY
        if any(row.amount_paise != extra for row in credits):
            bad("the wrong compensation was paid")

        if p.last_status != "FAILED":
            if reversals or credits:
                bad(f"money moved although the payment {p.last_status.lower()}")
            allowed = {"SUCCEEDED": {"REJECTED"}, "PENDING": {"MANUAL_REVIEW"}}[p.last_status]
            if finished and any(case.state not in allowed for case in cases[ref]):
                bad(f"ended as {cases[ref][0].state} although it {p.last_status.lower()}")

        if len(cases[ref]) > 1:
            bad(f"has {len(cases[ref])} cases")
        if not cases[ref]:
            if reversals or credits:
                bad("money moved without a case")
            if finished and p.last_status == "FAILED":
                bad("lost: it failed, and nobody noticed")
            continue
        case = cases[ref][0]

        # The history must be one unbroken chain that ends where the case is now.
        state = None
        for event in history[case.id]:
            if event.from_state != state:
                bad(f"history jumps from {state} to {event.from_state}")
            state = event.to_state
        if state != case.state:
            bad(f"history ends at {state}, but the case is {case.state}")

        # Whatever we say the bank confirmed must be in the bank's own records.
        pairs = [("REVERSAL", "REVERSAL_CONFIRMED", reversals)]
        pairs.append(("COMPENSATION", "COMPENSATION_CONFIRMED", credits))
        for kind, event, rows in pairs:
            movement = movements[case.id].get(kind)
            confirmed = movement is not None and movement.status == "CONFIRMED"
            if confirmed != (event in events[case.id]):
                bad(f"{kind.lower()} and ledger disagree")
            if confirmed:
                if not rows:
                    bad(f"{kind.lower()} is confirmed here, but the bank never paid it")
                elif (movement.bank_reference, movement.bank_completed_at) != (
                    rows[0].bank_reference,
                    rows[0].completed_at,
                ):
                    bad(f"{kind.lower()} has another reference or time at the bank")
                elif events[case.id].get(event) != rows[0].amount_paise:
                    bad(f"{kind.lower()} has another amount in the ledger")
            elif rows and case.state in ("CLOSED", "REJECTED", "PAID_ANOTHER_WAY"):
                bad(f"the bank paid the {kind.lower()}, but we ended the case without knowing")

        if case.state in ("CLOSED", "REJECTED", "PAID_ANOTHER_WAY"):
            for account in OWED:
                if books[case.id][account] != 0:
                    bad(f"ended with {account} {books[case.id][account]}")
        if case.state == "CLOSED":
            if not reversals:
                bad("closed, but the money was never returned")
            if extra and not credits:
                bad("closed without its compensation")
        if case.state == "PAID_ANOTHER_WAY":
            if case.id not in other:
                bad("paid another way without an approved payment")
            if not refused[ref]:
                bad("paid another way, but the bank never refused")
        if finished and p.last_status == "FAILED":
            expected = "PAID_ANOTHER_WAY" if refused[ref] else "CLOSED"
            if case.state != expected:
                bad(f"ended as {case.state} instead of {expected}")
    return problems
