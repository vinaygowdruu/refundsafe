"""The approver and the operations team, who finish what the system leaves to them."""

from sqlalchemy import text

from break_it.arena import Arena
from refundsafe.cases.approvals import decide_approval
from refundsafe.cases.other_payment import (
    PaymentRefused,
    decide_other_payment,
    propose_other_payment,
)
from refundsafe.cases.review import ReviewRefused, review_case
from refundsafe.money.bank_client import BankClient


class People:
    def __init__(self, arena: Arena):
        self.arena = arena
        self.bank = BankClient(arena.http)
        roles = {"operator": "OPERATIONS", "approver": "APPROVER", "checker": "APPROVER"}
        with arena.owner.begin() as conn:
            self.ids = {
                name: conn.execute(
                    text("INSERT INTO users (username, role) VALUES (:n, :r) RETURNING id"),
                    {"n": name, "r": role},
                ).scalar_one()
                for name, role in roles.items()
            }

    def _cases(self, state: str) -> list:
        sql = (
            "SELECT c.id, (SELECT m.status FROM movements m WHERE m.case_id = c.id"
            " ORDER BY m.id DESC LIMIT 1) AS movement FROM cases c WHERE state = :s ORDER BY id"
        )
        with self.arena.app.connect() as conn:
            return conn.execute(text(sql), {"s": state}).all()

    def approve_all(self) -> int:
        waiting = self._cases("AWAITING_APPROVAL")
        for case in waiting:
            with self.arena.app.begin() as conn:
                decide_approval(
                    conn,
                    case.id,
                    self.ids["approver"],
                    approved=True,
                    reason="Checked",
                    now=self.arena.clock.now(),
                )
        return len(waiting)

    def review_all(self) -> int:
        """Look at every case that waits for a person. Returns how many moved on."""
        moved = 0
        for case in self._cases("MANUAL_REVIEW"):
            try:
                if case.movement == "REFUSED":
                    self._pay_another_way(case.id)
                else:
                    review_case(
                        self.arena.app,
                        self.bank,
                        case.id,
                        self.ids["operator"],
                        reason="Looked again",
                        now=self.arena.clock.now(),
                    )
                moved += 1
            except ReviewRefused:
                pass  # still pending at the bank
        return moved

    def _pay_another_way(self, case_id: int) -> None:
        now = self.arena.clock.now()

        def propose(paise: int) -> None:
            with self.arena.app.begin() as conn:
                propose_other_payment(
                    conn,
                    case_id,
                    self.ids["operator"],
                    amount=paise,
                    reference=f"NEFT-{case_id}",
                    paid_at=now,
                    reason="Account closed",
                    now=now,
                )

        try:
            propose(1)
        except PaymentRefused as error:
            # Like a person, read the amount from the message and pay exactly that.
            rupees = str(error).split("Rs ")[1].split(", ")[0].replace(",", "")
            propose(round(float(rupees) * 100))
        decide_other_payment(
            self.arena.app,
            self.bank,
            case_id,
            self.ids["checker"],
            approved=True,
            reason="On the statement",
            now=now,
        )
