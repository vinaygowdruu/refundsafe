"""Asks the bank about unfinished payments and opens a case for each failed one."""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine, Row, text

from refundsafe.cases.decide import apply_decision
from refundsafe.cases.states import State
from refundsafe.cases.store import move_case, open_case
from refundsafe.money.bank_client import BankClient
from refundsafe.rules.engine import BankStatus, PaymentKind, RuleSet, deadline, indian_date
from refundsafe.rules.store import RulesUnavailable, load_rules
from refundsafe.tries import three_tries


class Detector:
    def __init__(
        self,
        engine: Engine,
        bank: BankClient,
        *,
        clock: Callable[[], datetime],
        sleep: Callable[[float], None],
        actor: str = "detector",
    ):
        self._engine, self._bank, self._clock, self._sleep = engine, bank, clock, sleep
        self._actor = actor

    def run_once(self) -> int:
        """Look at every unfinished payment once. Returns how many cases were opened."""
        with self._engine.connect() as conn:
            payments = conn.execute(
                text(
                    "SELECT * FROM payments p WHERE bank_status <> 'SUCCEEDED'"
                    " AND NOT EXISTS (SELECT FROM cases c WHERE c.payment_id = p.id)"
                    " ORDER BY paid_at, id"
                )
            ).all()
        if not payments:
            return 0
        rules, problem = three_tries(self._load_rules, lambda found: found[0], self._sleep)
        return sum(self._look_at(payment, rules, problem) for payment in payments)

    def look_at_one(self, payment_id: int) -> None:
        """Look at one payment now, for example because its customer sent a message."""
        with self._engine.connect() as conn:
            payment = conn.execute(
                text(
                    "SELECT * FROM payments p WHERE id = :id"
                    " AND NOT EXISTS (SELECT FROM cases c WHERE c.payment_id = p.id)"
                ),
                {"id": payment_id},
            ).one_or_none()
        if payment is not None:
            rules, problem = three_tries(self._load_rules, lambda found: found[0], self._sleep)
            self._look_at(payment, rules, problem)

    def _load_rules(self) -> tuple[RuleSet | None, str | None]:
        try:
            with self._engine.connect() as conn:
                return load_rules(conn, self._clock()), None
        except RulesUnavailable as error:
            return None, str(error)

    def _look_at(self, payment: Row, rules: RuleSet | None, problem: str | None) -> bool:
        def ask():
            return self._bank.payment(payment.transaction_id, payment.kind, payment.amount_paise)

        def is_due() -> bool:
            due = deadline(PaymentKind(payment.kind), payment.paid_at, rules)
            return indian_date(self._clock()) >= due

        status, conflict = ask()
        if status is None and conflict is None:
            if rules and not is_due():
                return False  # ask again on the next round
            status, conflict = three_tries(ask, any, self._sleep)

        if status is BankStatus.SUCCEEDED:
            self._save_status(payment, status)
            return False
        if rules and status is BankStatus.PENDING and not is_due():
            return False
        return self._open(payment, status, conflict, rules, problem)

    def _open(self, payment, status, conflict, rules, problem) -> bool:
        now = self._clock()
        with self._engine.begin() as conn:
            case = open_case(conn, payment.id, rules, actor=self._actor, now=now)
            if not case.created:
                return False  # another detector was faster
            if status is not None:
                conn.execute(
                    text("UPDATE payments SET bank_status = :s WHERE id = :id"),
                    {"s": status, "id": payment.id},
                )
            if conflict:
                reason = f"The bank disagrees: {conflict}"
            elif rules is None:
                reason = f"Rules missing after 3 tries: {problem}"
            elif status is None:
                reason = "The bank did not answer about this payment by the deadline"
            else:
                apply_decision(conn, case.id, status, actor=self._actor, now=now)
                return True
            move_case(conn, case.id, State.MANUAL_REVIEW, actor=self._actor, reason=reason, now=now)
            return True

    def _save_status(self, payment: Row, status: BankStatus) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text("UPDATE payments SET bank_status = :s WHERE id = :id"),
                {"s": status, "id": payment.id},
            )
