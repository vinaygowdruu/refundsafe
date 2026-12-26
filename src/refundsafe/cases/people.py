"""Who may act on a case (design, section 8)."""

from sqlalchemy import Connection, text

from refundsafe.masking import mask_phones


class NotAllowed(PermissionError):
    """This person may not do this."""


def actor_name(user_id: int) -> str:
    return f"user:{user_id}"


def check_person(conn: Connection, user_id: int, case_id: int, *, role: str, who: str) -> None:
    """Refuse anyone without the role, and anyone who is the customer on the case."""
    user = conn.execute(
        text("SELECT role, customer_id FROM users WHERE id = :id"), {"id": user_id}
    ).one_or_none()
    if user is None or user.role != role:
        raise NotAllowed(f"Only {who} may do this")
    customer_id = conn.execute(
        text(
            "SELECT p.customer_id FROM cases c JOIN payments p ON p.id = c.payment_id"
            " WHERE c.id = :id"
        ),
        {"id": case_id},
    ).scalar_one()
    if user.customer_id == customer_id:
        raise NotAllowed("Nobody may work on their own refund")


def check_reason(reason: str) -> str:
    """Clean up a note before it is saved for ever. Phone numbers are masked."""
    reason = mask_phones(reason.replace("\x00", "").strip())
    if not reason:
        raise NotAllowed("A reason is needed")
    return reason


def has_worked_on(conn: Connection, user_id: int, case_id: int) -> bool:
    return conn.execute(
        text("SELECT EXISTS (SELECT FROM audit_events WHERE case_id = :c AND actor = :a)"),
        {"c": case_id, "a": actor_name(user_id)},
    ).scalar_one()
