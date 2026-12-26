"""Moves money safely (design, section 4).

1. Save the movement and its key, and commit.
2. Call the bank, with no database transaction open.
3. Save the result, the ledger entries and the case's new state together.

If anything is unclear, ask the bank about the key before sending it again.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine, Row, text

from refundsafe.cases.states import State
from refundsafe.cases.store import move_case, note_case
from refundsafe.money.bank_client import BankClient, Outcome, Reply
from refundsafe.money.ledger import Account, Event, balances, post
from refundsafe.rules.engine import compensation
from refundsafe.rules.store import load_version

LEASE = timedelta(seconds=60)
WAITS = [2, 4, 8, 16, 32]  # seconds before each status check
RESEND_LIMIT = timedelta(hours=24)

REVERSAL, COMPENSATION = "REVERSAL", "COMPENSATION"
CRASH_POINTS = [  # named moments where the tests can kill the worker
    "claimed",
    "reversal saved",
    "reversal answered",
    "reversal confirmed",
    "compensation saved",
    "compensation answered",
    "compensation confirmed",
]


class LostLease(Exception):
    """This worker was too slow, so another one may have the case now."""


@dataclass(frozen=True)
class Movement:
    kind: str
    key: str
    transaction_id: str
    amount: int
    first_sent_at: datetime
    is_new: bool

    @property
    def asked(self) -> tuple[str, str, str, int]:
        return self.kind, self.key, self.transaction_id, self.amount


class Worker:
    def __init__(
        self,
        engine: Engine,
        bank: BankClient,
        *,
        name: str,
        clock: Callable[[], datetime],
        at: Callable[[str], None] = lambda point: None,
    ):
        self._engine, self._bank, self._name = engine, bank, name
        self._clock, self._at = clock, at

    def run_once(self) -> bool:
        """Take one case and work on it until it ends or must wait. False: nothing to do."""
        case_id = self._claim()
        if case_id is None:
            return False
        self._at("claimed")
        try:
            while self._step(case_id):
                pass
        except LostLease:
            pass  # the case is safe: whoever holds it now asks the bank first
        return True

    def next_time(self) -> datetime | None:
        """When the next case can be worked on, or None if there are none."""
        with self._engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT min(greatest(coalesce(c.leased_until, :now),"
                    " coalesce(m.next_check_at, :now)))"
                    " FROM cases c LEFT JOIN movements m ON m.case_id = c.id AND m.status = 'SENT'"
                    " WHERE c.state IN ('READY', 'REVERSING', 'REVERSED', 'COMPENSATING')"
                ),
                {"now": self._clock()},
            ).scalar()

    def _claim(self) -> int | None:
        now = self._clock()
        with self._engine.begin() as conn:
            return conn.execute(
                text(
                    "UPDATE cases SET leased_by = :name, leased_until = :until WHERE id = ("
                    " SELECT c.id FROM cases c"
                    " LEFT JOIN movements m ON m.case_id = c.id AND m.status = 'SENT'"
                    " WHERE c.state IN ('READY', 'REVERSING', 'REVERSED', 'COMPENSATING')"
                    " AND (c.leased_until IS NULL OR c.leased_until <= :now)"
                    " AND (m.next_check_at IS NULL OR m.next_check_at <= :now)"
                    " ORDER BY c.deadline, c.id LIMIT 1 FOR UPDATE OF c SKIP LOCKED)"
                    " RETURNING id"
                ),
                {"name": self._name, "until": now + LEASE, "now": now},
            ).scalar()

    def _step(self, case_id: int) -> bool:
        """Do one step. Returns True if there is more to do now."""
        with self._engine.begin() as conn:
            case = self._lock(conn, case_id)
            movement = self._prepare(conn, case)
        if movement is None:
            return False
        name = movement.kind.lower()
        if movement.is_new:
            self._at(f"{name} saved")
            reply = self._send(movement)
        else:
            reply = self._bank.check(*movement.asked)
            if reply.outcome is Outcome.NOT_FOUND and not self._too_old(movement):
                # The first request may still be travelling. The same key makes this safe.
                reply = self._send(movement)
        self._at(f"{name} answered")
        with self._engine.begin() as conn:
            more = self._save_reply(conn, self._lock(conn, case_id), movement, reply)
        if reply.outcome is Outcome.COMPLETED:
            self._at(f"{name} confirmed")
        return more

    def _lock(self, conn: Connection, case_id: int) -> Row:
        """Lock the case, check that it is still ours, and keep it for longer."""
        now = self._clock()
        case = conn.execute(
            text(
                "SELECT c.id, c.state, c.deadline, c.rule_version, c.leased_by, c.leased_until,"
                " p.amount_paise, p.transaction_id FROM cases c"
                " JOIN payments p ON p.id = c.payment_id WHERE c.id = :id FOR UPDATE OF c"
            ),
            {"id": case_id},
        ).one()
        if case.leased_by != self._name or case.leased_until <= now:
            raise LostLease
        conn.execute(
            text("UPDATE cases SET leased_until = :until WHERE id = :id"),
            {"until": now + LEASE, "id": case_id},
        )
        return case

    def _prepare(self, conn: Connection, case: Row) -> Movement | None:
        """Save what we are about to do, or find what was already sent."""
        match State(case.state):
            case State.READY:
                self._move(conn, case, State.REVERSING, "Reversal sent to the bank")
                return self._new_movement(conn, case, REVERSAL, case.amount_paise)
            case State.REVERSED:
                done = self._movement_row(conn, case, REVERSAL)
                rules = load_version(conn, case.rule_version)
                amount = compensation(done.bank_completed_at, case.deadline, rules)
                if amount == 0:
                    self._close(conn, case, "Returned on time")
                    return None
                reason = "Returned late, so compensation is due"
                self._move(conn, case, State.COMPENSATING, reason, rule_id="COMPENSATION")
                post(conn, case.id, Event.COMPENSATION_DUE, amount, now=self._clock())
                return self._new_movement(conn, case, COMPENSATION, amount)
            case State.REVERSING | State.COMPENSATING:
                kind = REVERSAL if case.state == State.REVERSING else COMPENSATION
                row = self._movement_row(conn, case, kind)
                return Movement(
                    kind, row.key, case.transaction_id, row.amount_paise, row.first_sent_at, False
                )
        raise LostLease  # the case has moved on

    def _new_movement(self, conn: Connection, case: Row, kind: str, amount: int) -> Movement:
        now = self._clock()
        key = f"rs:{case.id}:{kind.lower()}"
        conn.execute(
            text(
                "INSERT INTO movements (case_id, kind, key, amount_paise, first_sent_at)"
                " VALUES (:case_id, :kind, :key, :amount, :now)"
            ),
            {"case_id": case.id, "kind": kind, "key": key, "amount": amount, "now": now},
        )
        return Movement(kind, key, case.transaction_id, amount, now, True)

    def _send(self, movement: Movement) -> Reply:
        # The worker may have been frozen since it saved the movement.
        if self._too_old(movement):
            return Reply(Outcome.UNCLEAR, reason="Not sent: more than 24 hours have passed")
        return self._bank.send(*movement.asked)

    def _too_old(self, movement: Movement) -> bool:
        return self._clock() - movement.first_sent_at >= RESEND_LIMIT

    def _save_reply(self, conn: Connection, case: Row, movement: Movement, reply: Reply) -> bool:
        match reply.outcome:
            case Outcome.COMPLETED:
                return self._confirm(conn, case, movement, reply)
            case Outcome.REFUSED:
                self._update_movement(conn, case, movement, status="REFUSED")
                self._ask_person(conn, case, f"The bank refused: {reply.reason}")
            case Outcome.CONFLICT:
                self._ask_person(conn, case, f"The bank disagrees: {reply.reason}")
            case Outcome.NOT_FOUND:
                reason = "The bank does not know the key, and 24 hours have passed"
                self._ask_person(conn, case, reason)
            case Outcome.IN_PROGRESS | Outcome.UNCLEAR:
                self._wait(conn, case, movement, reply)
        return False

    def _confirm(self, conn: Connection, case: Row, movement: Movement, reply: Reply) -> bool:
        self._update_movement(
            conn,
            case,
            movement,
            status="CONFIRMED",
            bank_reference=reply.bank_reference,
            bank_completed_at=reply.completed_at,
        )
        now = self._clock()
        found = "" if movement.is_new else ", found by asking about the same key"
        if movement.kind == REVERSAL:
            post(conn, case.id, Event.REVERSAL_CONFIRMED, movement.amount, now=now)
            self._move(conn, case, State.REVERSED, f"Bank reference {reply.bank_reference}{found}")
            return True
        post(conn, case.id, Event.COMPENSATION_CONFIRMED, movement.amount, now=now)
        reason = f"Compensation paid, bank reference {reply.bank_reference}{found}"
        self._close(conn, case, reason)
        return False

    def _wait(self, conn: Connection, case: Row, movement: Movement, reply: Reply) -> None:
        made = self._movement_row(conn, case, movement.kind).checks_made
        made += not movement.is_new
        if made >= len(WAITS):
            self._update_movement(conn, case, movement, checks_made=made)
            self._ask_person(conn, case, f"Still unclear after {made} checks")
            return
        now = self._clock()
        later = now + timedelta(seconds=WAITS[made])
        if reply.outcome is Outcome.IN_PROGRESS:
            what = "The bank is still working on it"
        else:
            what = "No clear reply from the bank"
        reason = f"{what}. Asking about the same key in {WAITS[made]} seconds"
        note_case(conn, case.id, actor=self._name, reason=reason, now=now)
        self._update_movement(conn, case, movement, checks_made=made, next_check_at=later)
        self._release(conn, case)

    def _close(self, conn: Connection, case: Row, reason: str) -> None:
        found = balances(conn, case.id)
        if found[Account.REFUND_OWED] or found[Account.COMPENSATION_OWED]:
            raise RuntimeError(f"Case {case.id} still owes money: {found}")
        self._move(conn, case, State.CLOSED, reason)
        self._release(conn, case)

    def _ask_person(self, conn: Connection, case: Row, reason: str) -> None:
        self._move(conn, case, State.MANUAL_REVIEW, reason)
        self._release(conn, case)

    def _move(self, conn, case, new: State, reason: str, rule_id: str | None = None) -> None:
        now = self._clock()
        move_case(conn, case.id, new, actor=self._name, reason=reason, rule_id=rule_id, now=now)

    def _release(self, conn: Connection, case: Row) -> None:
        conn.execute(
            text("UPDATE cases SET leased_by = NULL, leased_until = NULL WHERE id = :id"),
            {"id": case.id},
        )

    def _movement_row(self, conn: Connection, case: Row, kind: str) -> Row:
        return conn.execute(
            text("SELECT * FROM movements WHERE case_id = :id AND kind = :kind"),
            {"id": case.id, "kind": kind},
        ).one()

    def _update_movement(self, conn, case, movement: Movement, **values) -> None:
        columns = ", ".join(f"{name} = :{name}" for name in values)  # names come from this file
        conn.execute(
            text(f"UPDATE movements SET {columns} WHERE case_id = :id AND kind = :kind"),  # noqa: S608
            {**values, "id": case.id, "kind": movement.kind},
        )
