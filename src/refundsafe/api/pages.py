"""Reads what the pages show. Customer details are masked here, before any page sees them."""

from sqlalchemy import Connection, Row, text

from refundsafe.api import words
from refundsafe.cases.people import actor_name, has_worked_on
from refundsafe.masking import mask_name, mask_phones

PAGE_SIZE = 50
GROUPS = {
    "person": "c.state = 'MANUAL_REVIEW'",
    "approval": (
        "(c.state = 'AWAITING_APPROVAL' OR EXISTS (SELECT FROM other_payments o"
        " WHERE o.case_id = c.id AND o.status = 'PROPOSED'))"
    ),
    "working": "c.state IN ('OPEN', 'READY', 'REVERSING', 'REVERSED', 'COMPENSATING')",
    "finished": "c.state IN ('CLOSED', 'REJECTED', 'PAID_ANOTHER_WAY')",
    "all": "true",
}


def read_list(conn: Connection, show: str, page: int) -> dict:
    counts = conn.execute(
        text(
            "SELECT "
            + ", ".join(
                f'count(*) FILTER (WHERE {sql}) AS "{name}"' for name, sql in GROUPS.items()
            )
            + " FROM cases c"
        )
    ).one()
    rows = conn.execute(
        text(
            "SELECT c.id, c.reference, c.state, c.deadline, p.transaction_id, p.kind,"
            " p.amount_paise FROM cases c JOIN payments p ON p.id = c.payment_id"
            f" WHERE {GROUPS[show]}"
            " ORDER BY c.deadline NULLS FIRST, c.id LIMIT :size OFFSET :skip"
        ),
        {"size": PAGE_SIZE, "skip": (page - 1) * PAGE_SIZE},
    )
    total = getattr(counts, show)
    return {
        "show": show,
        "page": page,
        "pages": max(1, -(-total // PAGE_SIZE)),
        "counts": dict(counts._mapping),
        "cases": [dict(row._mapping) for row in rows],
    }


def read_case(conn: Connection, case_id: int, user: Row) -> dict | None:
    case = conn.execute(
        text(
            "SELECT c.id, c.reference, c.state, c.deadline, c.rule_version, c.opened_at,"
            " p.transaction_id, p.kind, p.amount_paise, p.paid_at, p.customer_id,"
            " cu.name, cu.phone_masked FROM cases c JOIN payments p ON p.id = c.payment_id"
            " JOIN customers cu ON cu.id = p.customer_id WHERE c.id = :id"
        ),
        {"id": case_id},
    ).one_or_none()
    if case is None:
        return None

    def many(sql: str) -> list[dict]:
        return [dict(row._mapping) for row in conn.execute(text(sql), {"id": case_id})]

    staff = {
        actor_name(row.id): row.username
        for row in conn.execute(text("SELECT id, username FROM users"))
    }
    steps = many("SELECT * FROM audit_events WHERE case_id = :id ORDER BY id")
    for step in steps:
        step["who"] = staff.get(step["actor"], step["actor"].split(":")[0].split("#")[0])
        step["reason"] = mask_phones(step["reason"])
    found = dict(case._mapping)
    found["customer"] = f"{mask_name(found.pop('name'))}, {found.pop('phone_masked')}"
    is_own = found.pop("customer_id") == user.customer_id
    found |= {
        "steps": steps,
        "movements": many("SELECT * FROM movements WHERE case_id = :id ORDER BY id"),
        "ledger": many(
            "SELECT t.recorded_at, t.event, e.account, e.debit_paise, e.credit_paise"
            " FROM ledger_transactions t JOIN ledger_entries e ON e.transaction_id = t.id"
            " WHERE t.case_id = :id ORDER BY e.id"
        ),
        "other_payments": many("SELECT * FROM other_payments WHERE case_id = :id ORDER BY id"),
    }
    found["action"], found["notice"] = _what_next(conn, found, user, is_own)
    return found


def _what_next(conn: Connection, case: dict, user: Row, is_own: bool) -> tuple[str, str]:
    """The form to show this person, and a sentence that explains it.

    This only decides what is shown. The rules are enforced again when a form is sent.
    """
    proposed = any(p["status"] == "PROPOSED" for p in case["other_payments"])
    refused = bool(case["movements"]) and case["movements"][-1]["status"] == "REFUSED"
    action, role, notice = "", "", ""
    if case["state"] == "AWAITING_APPROVAL":
        action, role = "approval", "APPROVER"
        notice = "The amount is above the automatic limit, so an approver must decide."
    elif case["state"] == "MANUAL_REVIEW" and proposed:
        action, role = "other-payment/decision", "APPROVER"
        notice = "Operations says the customer was paid another way. An approver must agree."
    elif case["state"] == "MANUAL_REVIEW" and refused:
        action, role = "other-payment", "OPERATIONS"
        notice = "The bank refused for good. Operations must record how the customer was paid."
    elif case["state"] == "MANUAL_REVIEW":
        action, role = "review", "OPERATIONS"
        notice = "Operations can ask for another look. The bank and the rules decide the rest."
    if not action or user.role != role:
        return "", notice
    if is_own:
        return "", "This is your own refund, so you cannot act on it."
    if role == "APPROVER" and has_worked_on(conn, user.id, case["id"]):
        return "", "You have already worked on this case, so another approver must decide."
    return action, notice


def read_my_list(conn: Connection, customer_id: int) -> list[dict]:
    rows = conn.execute(
        text(
            "SELECT c.reference, c.state, p.transaction_id, p.amount_paise, p.paid_at"
            " FROM cases c JOIN payments p ON p.id = c.payment_id"
            " WHERE p.customer_id = :id ORDER BY p.paid_at DESC, c.id DESC"
        ),
        {"id": customer_id},
    )
    return [_for_customer(row) for row in rows]


def read_my_case(conn: Connection, customer_id: int, reference: str) -> dict | None:
    """Only ever looks among this customer's own cases."""
    row = conn.execute(
        text(
            "SELECT c.id, c.reference, c.state, c.deadline, p.transaction_id, p.amount_paise,"
            " p.paid_at FROM cases c JOIN payments p ON p.id = c.payment_id"
            " WHERE p.customer_id = :id AND c.reference = :reference"
        ),
        {"id": customer_id, "reference": reference},
    ).one_or_none()
    if row is None:
        return None
    found = _for_customer(row)
    case_id = found.pop("id")
    found["paid"] = [
        {
            "what": words.MOVEMENTS[m.kind],
            "amount_paise": m.amount_paise,
            "bank_reference": m.bank_reference,
            "at": m.bank_completed_at,
        }
        for m in conn.execute(
            text(
                "SELECT * FROM movements WHERE case_id = :id AND status = 'CONFIRMED' ORDER BY id"
            ),
            {"id": case_id},
        )
    ] + [
        {
            "what": "Paid another way",
            "amount_paise": o.refund_paise + o.compensation_paise,
            "bank_reference": o.reference,
            "at": o.paid_at,
        }
        for o in conn.execute(
            text("SELECT * FROM other_payments WHERE case_id = :id AND status = 'APPROVED'"),
            {"id": case_id},
        )
    ]
    return found


def read_my_payments(conn: Connection, customer_id: int, *, with_cases: bool) -> list[dict]:
    """The customer's own recent payments, with or without those that have a case."""
    rows = conn.execute(
        text(
            "SELECT id, transaction_id, kind, amount_paise, paid_at FROM payments p"
            " WHERE customer_id = :id"
            " AND (:with_cases OR NOT EXISTS (SELECT FROM cases c WHERE c.payment_id = p.id))"
            " ORDER BY paid_at DESC, id DESC LIMIT 20"
        ),
        {"id": customer_id, "with_cases": with_cases},
    )
    return [dict(row._mapping) for row in rows]


def read_my_message(conn: Connection, customer_id: int, complaint_id: int) -> dict | None:
    row = conn.execute(
        text(
            "SELECT m.message, m.result, m.received_at, p.bank_status, p.transaction_id,"
            " p.amount_paise, c.state, c.reference FROM complaints m"
            " LEFT JOIN payments p ON p.id = m.payment_id"
            " LEFT JOIN cases c ON c.payment_id = p.id"
            " WHERE m.id = :id AND m.customer_id = :customer_id"
        ),
        {"id": complaint_id, "customer_id": customer_id},
    ).one_or_none()
    if row is None:
        return None
    found = dict(row._mapping)
    state, bank_status, result = found.pop("state"), found.pop("bank_status"), found["result"]
    if result == "FOUND":
        if state:
            found["answer"] = words.CUSTOMER[state]
        else:
            found["answer"] = words.NO_CASE.get(bank_status, words.NO_CASE["PENDING"])
    else:
        found["answer"] = words.ANSWERS[result]
    may_choose = result in ("NOT_FOUND", "CHOOSE")
    found["payments"] = read_my_payments(conn, customer_id, with_cases=True) if may_choose else []
    return found


def read_messages(conn: Connection) -> list[dict]:
    """Messages that wait for a person, oldest first."""
    rows = conn.execute(
        text(
            "SELECT m.id, m.message, m.received_at, m.customer_id, cu.name, cu.phone_masked"
            " FROM complaints m JOIN customers cu ON cu.id = m.customer_id"
            " WHERE m.result = 'NEEDS_PERSON' ORDER BY m.received_at, m.id LIMIT 50"
        )
    ).all()
    found = []
    for row in rows:
        message = dict(row._mapping)
        message["customer"] = f"{mask_name(message.pop('name'))}, {message.pop('phone_masked')}"
        message["payments"] = read_my_payments(conn, message.pop("customer_id"), with_cases=True)
        found.append(message)
    return found


def _for_customer(row: Row) -> dict:
    found = dict(row._mapping)
    state = found.pop("state")
    found["status"] = words.CUSTOMER[state]
    found["tone"] = "done" if words.TONE.get(state) == "done" else "work"
    return found
